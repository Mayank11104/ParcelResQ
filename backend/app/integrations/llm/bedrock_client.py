"""Secure, lazy-initialized Amazon Bedrock Runtime client using Boto3 Converse API."""

import asyncio
from collections.abc import Callable, Iterable, Mapping
import logging
import threading
import time
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    CredentialRetrievalError,
    EndpointConnectionError,
    NoCredentialsError,
    ParamValidationError,
    PartialCredentialsError,
    ProfileNotFound,
    ReadTimeoutError,
)
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.integrations.llm.exceptions import (
    BedrockAccessDeniedError,
    BedrockAuthenticationError,
    BedrockIntegrationError,
    BedrockInvalidResponseError,
    BedrockServiceUnavailableError,
    BedrockThrottlingError,
    BedrockTimeoutError,
    BedrockUnknownError,
    BedrockValidationError,
)
from app.integrations.llm.schemas import (
    BedrockGenerateTextRequest,
    BedrockGenerateTextResult,
)

logger = logging.getLogger(__name__)

_PROVIDER_NAME = "bedrock"
_DETERMINISTIC_TEMPERATURE = 0.0

# Models verified via AWS CLI Converse API to reject the `temperature` parameter.
_MODELS_WITHOUT_TEMPERATURE: frozenset[str] = frozenset(
    {
        "in.moonshotai.kimi-k3.1",
        "moonshotai.kimi-k3.1",
    }
)

# Verified India-geographic inference destination regions.
APPROVED_INDIA_GEOGRAPHIC_DESTINATIONS: frozenset[str] = frozenset(
    {"ap-south-1", "ap-south-2"}
)

# Explicit allowlist of live-verified India-geographic inference profiles.
# Evidence verified live via `aws bedrock get-inference-profile` in ap-south-1 (2026-12-26):
# - `in.moonshotai.kimi-k3.1` (`SYSTEM_DEFINED`, `ACTIVE`) targets strictly:
#   - `arn:aws:bedrock:ap-south-1::foundation-model/moonshotai.kimi-k3.1`
#   - `arn:aws:bedrock:ap-south-2::foundation-model/moonshotai.kimi-k3.1`
# IMPORTANT: India-geographic cross-region routing (`ap-south-1` + `ap-south-2`) is NOT
# single-region `ap-south-1` processing and does NOT by itself establish full regulatory
# or contractual data-residency compliance (which also covers logs, backups, EBS/S3
# snapshots, TMS region, IAM, and DPDP/legal obligations).
VERIFIED_INDIA_INFERENCE_PROFILES: dict[str, frozenset[str]] = {
    "in.moonshotai.kimi-k3.1": frozenset({"ap-south-1", "ap-south-2"}),
}

_AUTH_ERROR_CODES = frozenset(
    {
        "UnrecognizedClientException",
        "InvalidSignatureException",
        "ExpiredTokenException",
        "InvalidClientTokenId",
        "AuthFailure",
    }
)
_THROTTLING_ERROR_CODES = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "LimitExceededException",
    }
)
_TRANSIENT_SERVICE_ERROR_CODES = frozenset(
    {
        "ServiceUnavailableException",
        "InternalServerException",
        "ModelNotReadyException",
    }
)
_VALIDATION_ERROR_CODES = frozenset({"ValidationException"})


def supports_temperature(model_id: str) -> bool:
    """Return False for Bedrock models verified to reject Converse `temperature`."""
    norm_model = (model_id or "").strip().lower()
    return norm_model not in _MODELS_WITHOUT_TEMPERATURE


def is_india_resident_bedrock_route(
    region: str,
    model_id: str,
    *,
    destination_regions: Iterable[str] | None = None,
) -> bool:
    """Return True ONLY for explicitly allowlisted India-geographic inference profiles.

    Never assumes arbitrary `in.*` prefixes are India-resident. Fails closed for:
    - `global.*`, `apac.*`, `us.*`, `eu.*`, `jp.*` profiles
    - Unverified `in.*` profiles or unknown model IDs
    - Direct `amazon.nova-*` models in `ap-south-1` (no single-region `ON_DEMAND`)
    - Missing/empty `destination_regions` when caller supplies metadata
    - Any destination region outside `APPROVED_INDIA_GEOGRAPHIC_DESTINATIONS`
      or outside the profile's allowlisted destination set.

    Note: Passing this check proves India-geographic cross-region routing only
    (`ap-south-1` / `ap-south-2`), NOT single-region processing or full legal
    regulatory/contractual data-residency compliance.
    """
    norm_region = (region or "").strip().lower()
    norm_model = (model_id or "").strip().lower()
    if norm_region not in APPROVED_INDIA_GEOGRAPHIC_DESTINATIONS or not norm_model:
        return False

    allowed_destinations = VERIFIED_INDIA_INFERENCE_PROFILES.get(norm_model)
    if allowed_destinations is None:
        return False

    if destination_regions is not None:
        normalized_dests: set[str] = set()
        for dest in destination_regions:
            if not isinstance(dest, str) or not dest.strip():
                return False
            normalized_dests.add(dest.strip().lower())
        if not normalized_dests:
            return False
        if not normalized_dests.issubset(APPROVED_INDIA_GEOGRAPHIC_DESTINATIONS):
            return False
        if not normalized_dests.issubset(allowed_destinations):
            return False

    return True


class BedrockLLMClient:
    """Isolated Bedrock Runtime Converse provider with lazy credential resolution.

    Security notes:
    - Does not store AWS access/secret keys; relies on AWS SDK default credential
      chain (`aws_profile` when configured locally, IAM role in production).
    - Makes zero network or Boto3 session calls during import or `__init__`.
    - Enforces configured inference profile (`bedrock_model_id`), timeouts,
      bounded retries, strict input/output bounds, and PII/prompt-free logging.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        runtime_client: Any | None = None,
        session_factory: Callable[..., Any] | None = None,
    ) -> None:
        cfg = settings or get_settings()

        region = (cfg.aws_region or "").strip()
        if not region:
            raise BedrockValidationError(
                "Configured AWS region cannot be empty",
                error_code="INVALID_AWS_REGION",
            )
        model_id = (cfg.bedrock_model_id or "").strip()
        if not model_id:
            raise BedrockValidationError(
                "Configured Bedrock model identifier cannot be empty",
                error_code="INVALID_MODEL_ID",
            )

        self._region: str = region
        self._profile: str | None = cfg.aws_profile
        self._model_id: str = model_id
        self._connect_timeout: int = cfg.bedrock_connect_timeout
        self._read_timeout: int = cfg.bedrock_read_timeout
        self._max_attempts: int = cfg.bedrock_max_attempts
        self._max_input_chars: int = cfg.bedrock_max_input_chars
        self._max_output_tokens: int = cfg.bedrock_max_output_tokens

        self._runtime_client: Any | None = runtime_client
        self._session_factory: Callable[..., Any] = (
            session_factory if session_factory is not None else boto3.session.Session
        )
        self._client_lock = threading.Lock()

    @property
    def region(self) -> str:
        return self._region

    @property
    def model_id(self) -> str:
        return self._model_id

    def _build_botocore_config(self) -> Config:
        return Config(
            region_name=self._region,
            connect_timeout=self._connect_timeout,
            read_timeout=self._read_timeout,
            retries={
                "max_attempts": self._max_attempts,
                "mode": "standard",
            },
        )

    def _get_runtime_client(self) -> Any:
        if self._runtime_client is not None:
            return self._runtime_client

        with self._client_lock:
            if self._runtime_client is not None:
                return self._runtime_client

            try:
                session_kwargs: dict[str, Any] = {"region_name": self._region}
                if self._profile is not None:
                    session_kwargs["profile_name"] = self._profile

                session = self._session_factory(**session_kwargs)
                self._runtime_client = session.client(
                    "bedrock-runtime",
                    region_name=self._region,
                    config=self._build_botocore_config(),
                )
                return self._runtime_client
            except (
                ProfileNotFound,
                NoCredentialsError,
                PartialCredentialsError,
                CredentialRetrievalError,
            ) as exc:
                raise BedrockAuthenticationError(
                    "AWS credentials or configured profile could not be resolved",
                    error_code=type(exc).__name__,
                ) from exc
            except BotoCoreError as exc:
                raise BedrockUnknownError(
                    "Unable to initialize Amazon Bedrock client",
                    error_code=type(exc).__name__,
                ) from exc

    def _validate_request(
        self, message: Any, max_tokens: Any
    ) -> tuple[str, int]:
        if isinstance(max_tokens, bool):
            raise BedrockValidationError(
                "max_tokens must be a positive integer",
                error_code="INVALID_MAX_TOKENS",
            )
        if not isinstance(message, str):
            raise BedrockValidationError(
                "Input message must be a non-empty string",
                error_code="INVALID_INPUT_MESSAGE",
            )

        try:
            validated = BedrockGenerateTextRequest(
                message=message,
                max_tokens=max_tokens,
            )
        except ValidationError as exc:
            raise BedrockValidationError(
                "Input prompt or token limit failed validation",
                error_code="INVALID_REQUEST_SCHEMA",
            ) from exc

        if len(validated.message) > self._max_input_chars:
            raise BedrockValidationError(
                f"Input message exceeds maximum length of {self._max_input_chars} characters",
                error_code="INPUT_TOO_LARGE",
            )

        effective_tokens = (
            validated.max_tokens
            if validated.max_tokens is not None
            else self._max_output_tokens
        )
        if effective_tokens > self._max_output_tokens:
            raise BedrockValidationError(
                f"max_tokens exceeds maximum limit of {self._max_output_tokens}",
                error_code="MAX_TOKENS_EXCEEDED",
            )

        return validated.message, effective_tokens

    def _parse_converse_response(self, response: Any) -> BedrockGenerateTextResult:
        if not isinstance(response, Mapping):
            raise BedrockInvalidResponseError(
                "Model provider returned an invalid response structure",
                error_code="INVALID_RESPONSE_TYPE",
            )

        metadata = response.get("ResponseMetadata")
        request_id: str | None = None
        if isinstance(metadata, Mapping) and isinstance(metadata.get("RequestId"), str):
            request_id = metadata["RequestId"].strip() or None

        output = response.get("output")
        if not isinstance(output, Mapping):
            raise BedrockInvalidResponseError(
                "Model response omitted output payload",
                error_code="MISSING_OUTPUT",
                request_id=request_id,
            )

        message_obj = output.get("message")
        if not isinstance(message_obj, Mapping):
            raise BedrockInvalidResponseError(
                "Model response omitted assistant message payload",
                error_code="MISSING_OUTPUT_MESSAGE",
                request_id=request_id,
            )

        content_blocks = message_obj.get("content")
        if not isinstance(content_blocks, list) or len(content_blocks) == 0:
            raise BedrockInvalidResponseError(
                "Model response contained no text content",
                error_code="EMPTY_CONTENT_BLOCKS",
                request_id=request_id,
            )

        # Consume strictly final text blocks; NEVER read, expose, persist, or log
        # `reasoningContent` (even if a provider unexpectedly adds sibling keys).
        text_parts: list[str] = []
        for block in content_blocks:
            if not isinstance(block, Mapping):
                continue
            if "reasoningContent" in block:
                continue
            if "text" in block and isinstance(block.get("text"), str):
                text_parts.append(block["text"])

        combined_text = "".join(text_parts).strip()
        if not combined_text:
            raise BedrockInvalidResponseError(
                "Model provider returned empty text output",
                error_code="EMPTY_TEXT_OUTPUT",
                request_id=request_id,
            )

        raw_stop = response.get("stopReason")
        stop_reason = raw_stop.strip() if isinstance(raw_stop, str) and raw_stop.strip() else None

        input_tokens: int | None = None
        output_tokens: int | None = None
        cache_read_input_tokens: int | None = None
        cache_write_input_tokens: int | None = None
        usage = response.get("usage")
        if isinstance(usage, Mapping):
            raw_in = usage.get("inputTokens")
            raw_out = usage.get("outputTokens")
            raw_cache_read = usage.get("cacheReadInputTokens")
            raw_cache_write = usage.get("cacheWriteInputTokens")
            if isinstance(raw_in, int) and not isinstance(raw_in, bool) and raw_in >= 0:
                input_tokens = raw_in
            if isinstance(raw_out, int) and not isinstance(raw_out, bool) and raw_out >= 0:
                output_tokens = raw_out
            if (
                isinstance(raw_cache_read, int)
                and not isinstance(raw_cache_read, bool)
                and raw_cache_read >= 0
            ):
                cache_read_input_tokens = raw_cache_read
            if (
                isinstance(raw_cache_write, int)
                and not isinstance(raw_cache_write, bool)
                and raw_cache_write >= 0
            ):
                cache_write_input_tokens = raw_cache_write

        return BedrockGenerateTextResult(
            text=combined_text,
            model_id=self._model_id,
            stop_reason=stop_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_input_tokens=cache_read_input_tokens,
            cache_write_input_tokens=cache_write_input_tokens,
            request_id=request_id,
        )

    @staticmethod
    def _translate_aws_exception(exc: Exception) -> BedrockIntegrationError:
        if isinstance(exc, BedrockIntegrationError):
            return exc

        if isinstance(exc, ParamValidationError):
            return BedrockValidationError(
                "Model invocation request failed SDK parameter validation",
                error_code="SDK_PARAM_VALIDATION_ERROR",
            )

        if isinstance(
            exc,
            (
                ProfileNotFound,
                NoCredentialsError,
                PartialCredentialsError,
                CredentialRetrievalError,
            ),
        ):
            return BedrockAuthenticationError(
                "AWS authentication failed using configured credentials",
                error_code=type(exc).__name__,
            )

        if isinstance(exc, (ReadTimeoutError, ConnectTimeoutError)):
            return BedrockTimeoutError(
                "Amazon Bedrock request timed out",
                error_code=type(exc).__name__,
                retryable=True,
            )

        if isinstance(exc, EndpointConnectionError):
            return BedrockServiceUnavailableError(
                "Unable to connect to Amazon Bedrock service endpoint",
                error_code="ENDPOINT_CONNECTION_ERROR",
                retryable=True,
            )

        if isinstance(exc, ClientError):
            err_payload = exc.response.get("Error", {}) if isinstance(exc.response, Mapping) else {}
            aws_code = str(err_payload.get("Code") or "ClientError")
            meta = (
                exc.response.get("ResponseMetadata", {})
                if isinstance(exc.response, Mapping)
                else {}
            )
            request_id = (
                meta.get("RequestId").strip()
                if isinstance(meta, Mapping) and isinstance(meta.get("RequestId"), str)
                else None
            )

            if aws_code == "AccessDeniedException":
                return BedrockAccessDeniedError(
                    "Access to configured Amazon Bedrock model was denied",
                    error_code=aws_code,
                    request_id=request_id,
                )
            if aws_code in _AUTH_ERROR_CODES:
                return BedrockAuthenticationError(
                    "AWS authentication failed while invoking Amazon Bedrock",
                    error_code=aws_code,
                    request_id=request_id,
                )
            if aws_code in _THROTTLING_ERROR_CODES:
                return BedrockThrottlingError(
                    "Amazon Bedrock request rate limit exceeded",
                    error_code=aws_code,
                    retryable=True,
                    request_id=request_id,
                )
            if aws_code == "ModelTimeoutException":
                return BedrockTimeoutError(
                    "Amazon Bedrock model processing timed out",
                    error_code=aws_code,
                    retryable=True,
                    request_id=request_id,
                )
            if aws_code in _VALIDATION_ERROR_CODES:
                return BedrockValidationError(
                    "Amazon Bedrock rejected invalid request parameters",
                    error_code=aws_code,
                    request_id=request_id,
                )
            if aws_code in _TRANSIENT_SERVICE_ERROR_CODES:
                return BedrockServiceUnavailableError(
                    "Amazon Bedrock service is temporarily unavailable",
                    error_code=aws_code,
                    retryable=True,
                    request_id=request_id,
                )
            return BedrockUnknownError(
                "Amazon Bedrock invocation failed with an unhandled provider error",
                error_code=aws_code,
                request_id=request_id,
            )

        if isinstance(exc, BotoCoreError):
            return BedrockUnknownError(
                "Amazon Bedrock SDK transport error occurred",
                error_code=type(exc).__name__,
            )

        return BedrockUnknownError(
            "Unexpected failure while invoking Amazon Bedrock",
            error_code="UNEXPECTED_PROVIDER_ERROR",
        )

    def generate_text(
        self,
        message: str,
        max_tokens: int | None = None,
        *,
        system_prompt: str | None = None,
    ) -> BedrockGenerateTextResult:
        """Invoke configured Amazon Bedrock model via Converse API without logging text/PII."""
        started = time.monotonic()
        request_id: str | None = None

        try:
            validated_message, effective_tokens = self._validate_request(
                message, max_tokens
            )
            inference_config: dict[str, Any] = {"maxTokens": effective_tokens}
            if supports_temperature(self._model_id):
                inference_config["temperature"] = _DETERMINISTIC_TEMPERATURE

            converse_kwargs: dict[str, Any] = {
                "modelId": self._model_id,
                "messages": [
                    {
                        "role": "user",
                        "content": [{"text": validated_message}],
                    }
                ],
                "inferenceConfig": inference_config,
            }
            if system_prompt is not None:
                if not isinstance(system_prompt, str) or not system_prompt.strip():
                    raise BedrockValidationError(
                        "system_prompt must be a non-empty string when provided",
                        error_code="INVALID_SYSTEM_PROMPT",
                    )
                if len(system_prompt) > 4000:
                    raise BedrockValidationError(
                        "system_prompt exceeds maximum length of 4000 characters",
                        error_code="SYSTEM_PROMPT_TOO_LARGE",
                    )
                converse_kwargs["system"] = [{"text": system_prompt}]

            client = self._get_runtime_client()
            raw_response = client.converse(**converse_kwargs)
            parsed = self._parse_converse_response(raw_response)
            request_id = parsed.request_id
            duration_ms = (time.monotonic() - started) * 1000.0
            logger.info(
                "provider=%s model_id=%s region=%s outcome=success duration_ms=%.1f request_id=%s",
                _PROVIDER_NAME,
                self._model_id,
                self._region,
                duration_ms,
                request_id or "none",
            )
            return parsed
        except Exception as exc:
            translated = self._translate_aws_exception(exc)
            duration_ms = (time.monotonic() - started) * 1000.0
            logger.warning(
                "provider=%s model_id=%s region=%s outcome=failure error_category=%s error_code=%s duration_ms=%.1f request_id=%s",
                _PROVIDER_NAME,
                self._model_id,
                self._region,
                type(translated).__name__,
                translated.error_code,
                duration_ms,
                translated.request_id or request_id or "none",
            )
            raise translated from exc

    async def agenerate_text(
        self,
        message: str,
        max_tokens: int | None = None,
        *,
        system_prompt: str | None = None,
    ) -> BedrockGenerateTextResult:
        """Async wrapper offloading blocking Boto3 Converse invocation to a worker thread."""
        return await asyncio.to_thread(
            self.generate_text,
            message,
            max_tokens,
            system_prompt=system_prompt,
        )
