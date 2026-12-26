"""Offline unit and security tests for Stage 5.1 Amazon Bedrock integration."""

import logging
from pathlib import Path
import re

import boto3
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    ParamValidationError,
    ProfileNotFound,
    ReadTimeoutError,
)
import pytest

from app.core.config import Settings
from app.core.logging import RedactingFormatter
from app.integrations.llm import (
    BedrockAccessDeniedError,
    BedrockAuthenticationError,
    BedrockGenerateTextResult,
    BedrockInvalidResponseError,
    BedrockLLMClient,
    BedrockServiceUnavailableError,
    BedrockThrottlingError,
    BedrockTimeoutError,
    BedrockUnknownError,
    BedrockValidationError,
    is_india_resident_bedrock_route,
    supports_temperature,
)
from app.main import create_app


def _bedrock_settings(**overrides) -> Settings:
    defaults = {
        "aws_region": "ap-south-1",
        "aws_profile": "parcelresq",
        "bedrock_model_id": "global.amazon.nova-2-lite-v1:0",
        "bedrock_connect_timeout": 5,
        "bedrock_read_timeout": 30,
        "bedrock_max_attempts": 3,
        "bedrock_max_input_chars": 12000,
        "bedrock_max_output_tokens": 1200,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class _StubRuntimeClient:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return self._handler(kwargs)


def _client_error(code: str, message: str = "Raw AWS secret internal detail arn:aws:iam::123456789012:role/Internal", request_id: str = "req-aws-99") -> ClientError:
    return ClientError(
        error_response={
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"RequestId": request_id, "HTTPStatusCode": 400},
        },
        operation_name="Converse",
    )


def test_successful_converse_invocation_and_configuration_propagation(caplog) -> None:
    caplog.set_level(logging.INFO)
    session_calls: list[dict] = []
    client_calls: list[dict] = []

    stub_runtime = _StubRuntimeClient(
        lambda _kwargs: {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [{"text": "  ParcelResQ Bedrock integration successful.  "}],
                }
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 14, "outputTokens": 6, "totalTokens": 20},
            "ResponseMetadata": {"RequestId": "req-ok-123"},
        }
    )

    class _FakeSession:
        def __init__(self, **kwargs) -> None:
            session_calls.append(kwargs)

        def client(self, service_name: str, **kwargs):
            client_calls.append({"service": service_name, **kwargs})
            return stub_runtime

    client = BedrockLLMClient(
        settings=_bedrock_settings(),
        session_factory=_FakeSession,
    )
    # Lazy init: creating client wrapper must NOT touch boto3 Session yet
    assert len(session_calls) == 0

    prompt_secret = "SYNTHETIC_PROMPT_NEVER_LOG_THIS"
    result = client.generate_text(prompt_secret, max_tokens=150)

    assert isinstance(result, BedrockGenerateTextResult)
    assert result.text == "ParcelResQ Bedrock integration successful."
    assert result.model_id == "global.amazon.nova-2-lite-v1:0"
    assert result.stop_reason == "end_turn"
    assert result.input_tokens == 14
    assert result.output_tokens == 6
    assert result.request_id == "req-ok-123"

    # Session & botocore Config validation
    assert session_calls == [{"region_name": "ap-south-1", "profile_name": "parcelresq"}]
    assert len(client_calls) == 1
    assert client_calls[0]["service"] == "bedrock-runtime"
    assert client_calls[0]["region_name"] == "ap-south-1"
    cfg = client_calls[0]["config"]
    assert cfg.region_name == "ap-south-1"
    assert cfg.connect_timeout == 5
    assert cfg.read_timeout == 30
    assert cfg.retries == {"max_attempts": 3, "mode": "standard"}

    # Exact Converse request structure
    assert len(stub_runtime.calls) == 1
    call = stub_runtime.calls[0]
    assert call["modelId"] == "global.amazon.nova-2-lite-v1:0"
    assert call["messages"] == [{"role": "user", "content": [{"text": prompt_secret}]}]
    assert call["inferenceConfig"] == {"maxTokens": 150, "temperature": 0.0}

    # Verify logging metadata present, prompt/completion absent
    formatter = RedactingFormatter("%(levelname)s:%(message)s")
    joined_logs = "\n".join(formatter.format(r) for r in caplog.records)
    assert "provider=bedrock" in joined_logs
    assert "model_id=global.amazon.nova-2-lite-v1:0" in joined_logs
    assert "region=ap-south-1" in joined_logs
    assert "req-ok-123" in joined_logs
    assert prompt_secret not in joined_logs
    assert "ParcelResQ Bedrock integration successful." not in joined_logs


def test_production_iam_role_mode_works_without_aws_profile() -> None:
    session_calls: list[dict] = []
    stub_runtime = _StubRuntimeClient(
        lambda _kwargs: {
            "output": {"message": {"role": "assistant", "content": [{"text": "OK"}]}},
            "stopReason": "end_turn",
            "ResponseMetadata": {"RequestId": "req-iam-1"},
        }
    )

    class _FakeSession:
        def __init__(self, **kwargs) -> None:
            session_calls.append(kwargs)

        def client(self, service_name: str, **kwargs):
            return stub_runtime

    # Blank or None AWS_PROFILE normalizes to None -> default IAM role credential chain
    settings_none = _bedrock_settings(aws_profile=None)
    settings_blank = _bedrock_settings(aws_profile="   ")
    assert settings_none.aws_profile is None
    assert settings_blank.aws_profile is None

    client = BedrockLLMClient(settings=settings_blank, session_factory=_FakeSession)
    res = client.generate_text("Health check ping")
    assert res.text == "OK"
    assert session_calls == [{"region_name": "ap-south-1"}]
    assert "profile_name" not in session_calls[0]


async def test_async_wrapper_executes_off_thread() -> None:
    stub = _StubRuntimeClient(
        lambda _kwargs: {
            "output": {"message": {"role": "assistant", "content": [{"text": "Async OK"}]}},
            "ResponseMetadata": {"RequestId": "req-async-1"},
        }
    )
    client = BedrockLLMClient(settings=_bedrock_settings(), runtime_client=stub)
    res = await client.agenerate_text("Ping", max_tokens=64)
    assert res.text == "Async OK"


def test_input_and_token_validation_rejects_bad_requests_before_sdk_call() -> None:
    stub = _StubRuntimeClient(lambda _kwargs: pytest.fail("Boto3 must not be invoked"))
    client = BedrockLLMClient(
        settings=_bedrock_settings(bedrock_max_input_chars=25, bedrock_max_output_tokens=100),
        runtime_client=stub,
    )

    for bad_msg in ["", "   ", "\n\t", None, 123]:  # type: ignore[list-item]
        with pytest.raises(BedrockValidationError):
            client.generate_text(bad_msg)  # type: ignore[arg-type]

    with pytest.raises(BedrockValidationError):
        client.generate_text("x" * 26)

    for bad_tokens in [0, -1, True, False, 101, 500]:
        with pytest.raises(BedrockValidationError):
            client.generate_text("Valid input", max_tokens=bad_tokens)  # type: ignore[arg-type]

    assert len(stub.calls) == 0


@pytest.mark.parametrize(
    "bad_response",
    [
        None,
        "raw-string",
        {},
        {"output": None},
        {"output": {"message": {}}},
        {"output": {"message": {"content": []}}},
        {"output": {"message": {"content": [{"toolUse": {"name": "hack"}}]}}},
        {"output": {"message": {"content": [{"text": "   "}]}}},
    ],
)
def test_malformed_and_empty_model_responses_rejected(bad_response) -> None:
    stub = _StubRuntimeClient(lambda _kwargs: bad_response)
    client = BedrockLLMClient(settings=_bedrock_settings(), runtime_client=stub)

    with pytest.raises(BedrockInvalidResponseError):
        client.generate_text("Synthetic prompt")


def test_aws_error_mappings_and_sanitization_never_leak_raw_details(caplog) -> None:
    caplog.set_level(logging.INFO)
    sensitive_prompt = "CUSTOMER_PRIVATE_PROMPT_TOKEN_XYZ"
    leaked_aws_msg = "INTERNAL_ARN_arn:aws:iam::999988887777:user/secret"

    error_matrix = [
        (_client_error("AccessDeniedException", leaked_aws_msg), BedrockAccessDeniedError),
        (_client_error("UnrecognizedClientException", leaked_aws_msg), BedrockAuthenticationError),
        (_client_error("InvalidSignatureException", leaked_aws_msg), BedrockAuthenticationError),
        (_client_error("ThrottlingException", leaked_aws_msg), BedrockThrottlingError),
        (_client_error("TooManyRequestsException", leaked_aws_msg), BedrockThrottlingError),
        (_client_error("ValidationException", leaked_aws_msg), BedrockValidationError),
        (_client_error("ModelTimeoutException", leaked_aws_msg), BedrockTimeoutError),
        (_client_error("ServiceUnavailableException", leaked_aws_msg), BedrockServiceUnavailableError),
        (_client_error("InternalServerException", leaked_aws_msg), BedrockServiceUnavailableError),
        (_client_error("SomeWeirdProviderError", leaked_aws_msg), BedrockUnknownError),
        (ReadTimeoutError(endpoint_url="https://bedrock.internal"), BedrockTimeoutError),
        (ConnectTimeoutError(endpoint_url="https://bedrock.internal"), BedrockTimeoutError),
        (EndpointConnectionError(endpoint_url="https://bedrock.internal"), BedrockServiceUnavailableError),
        (ParamValidationError(report=leaked_aws_msg), BedrockValidationError),
        (NoCredentialsError(), BedrockAuthenticationError),
        (ProfileNotFound(profile="missing_prof"), BedrockAuthenticationError),
    ]

    for exc_to_raise, expected_cls in error_matrix:
        def _raiser(_kwargs, e=exc_to_raise):
            raise e

        client = BedrockLLMClient(
            settings=_bedrock_settings(),
            runtime_client=_StubRuntimeClient(_raiser),
        )
        with pytest.raises(expected_cls) as exc_info:
            client.generate_text(sensitive_prompt)

        rendered_err = str(exc_info.value)
        assert "999988887777" not in rendered_err
        assert "INTERNAL_ARN" not in rendered_err
        assert "bedrock.internal" not in rendered_err
        assert sensitive_prompt not in rendered_err
        assert "missing_prof" not in rendered_err

    formatter = RedactingFormatter("%(levelname)s:%(message)s")
    joined_logs = "\n".join(formatter.format(r) for r in caplog.records)
    assert sensitive_prompt not in joined_logs
    assert "999988887777" not in joined_logs
    assert "INTERNAL_ARN" not in joined_logs


def test_no_aws_network_call_on_import_or_fastapi_startup(monkeypatch) -> None:
    def _forbidden_session(*_args, **_kwargs):
        raise AssertionError("boto3 Session must NOT be instantiated during startup")

    def _forbidden_client(*_args, **_kwargs):
        raise AssertionError("boto3 client must NOT be created during startup")

    monkeypatch.setattr(boto3.session, "Session", _forbidden_session)
    monkeypatch.setattr(boto3, "client", _forbidden_client)

    app = create_app()
    assert app.title == "ParcelResQ"


def test_no_aws_credentials_in_source_config_or_env_example() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    llm_files = list((backend_dir / "app" / "integrations" / "llm").glob("*.py"))
    targets = [
        *llm_files,
        backend_dir / "app" / "core" / "config.py",
        backend_dir / ".env.example",
        Path(__file__),
    ]
    key_pattern = re.compile(r"\b(?:AKIA|ASIA|AROA|AIDA)[A-Z0-9]{16}\b")
    secret_assign = "AWS_" + "SECRET_ACCESS_KEY="
    access_assign = "AWS_" + "ACCESS_KEY_ID="

    for path in targets:
        content = path.read_text(encoding="utf-8")
        assert key_pattern.search(content) is None, f"AWS key literal found in {path}"
        assert secret_assign not in content, f"Secret key entry found in {path}"
        assert access_assign not in content, f"Access key entry found in {path}"


def test_default_settings_use_kimi_k31_with_residency_guard_enabled() -> None:
    cfg = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",
    )
    assert cfg.bedrock_model_id == "in.moonshotai.kimi-k3.1"
    assert cfg.aws_region == "ap-south-1"
    assert cfg.bedrock_require_regional_residency is True
    assert cfg.bedrock_max_output_tokens == 2048
    assert supports_temperature("in.moonshotai.kimi-k3.1") is False
    assert supports_temperature("global.amazon.nova-2-lite-v1:0") is True


def test_kimi_omits_temperature_and_isolates_reasoning_content(caplog) -> None:
    caplog.set_level(logging.INFO)
    secret_reasoning = "INTERNAL_REASONING_TRACE_NEVER_EXPOSE_98765"
    stub_runtime = _StubRuntimeClient(
        lambda _kwargs: {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "reasoningContent": {
                                "reasoningText": {"text": secret_reasoning}
                            },
                            "text": "SHOULD_BE_IGNORED_SIBLING_TEXT",
                        },
                        {"text": '  {"intent":"unknown"}  '},
                    ],
                }
            },
            "stopReason": "end_turn",
            "usage": {
                "inputTokens": 7,
                "outputTokens": 777,
                "cacheReadInputTokens": 318,
                "cacheWriteInputTokens": 85,
            },
            "ResponseMetadata": {"RequestId": "req-kimi-1"},
        }
    )

    client = BedrockLLMClient(
        settings=_bedrock_settings(
            bedrock_model_id="in.moonshotai.kimi-k3.1",
            bedrock_max_output_tokens=2048,
        ),
        runtime_client=stub_runtime,
    )
    result = client.generate_text("Synthetic prompt", max_tokens=1600)

    # Kimi Converse request MUST NOT include temperature
    assert len(stub_runtime.calls) == 1
    inf_cfg = stub_runtime.calls[0]["inferenceConfig"]
    assert inf_cfg == {"maxTokens": 1600}
    assert "temperature" not in inf_cfg

    # Only clean final text block returned; reasoning & sibling keys dropped
    assert result.text == '{"intent":"unknown"}'
    assert secret_reasoning not in result.text
    assert "SHOULD_BE_IGNORED_SIBLING_TEXT" not in result.text
    assert result.model_id == "in.moonshotai.kimi-k3.1"
    assert result.input_tokens == 7
    assert result.output_tokens == 777
    assert result.cache_read_input_tokens == 318
    assert result.cache_write_input_tokens == 85

    # Reasoning trace MUST NOT appear in logs
    formatter = RedactingFormatter("%(levelname)s:%(message)s")
    joined_logs = "\n".join(formatter.format(r) for r in caplog.records)
    assert secret_reasoning not in joined_logs
    assert '{"intent":"unknown"}' not in joined_logs


def test_kimi_reasoning_only_response_fails_closed() -> None:
    stub_runtime = _StubRuntimeClient(
        lambda _kwargs: {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "reasoningContent": {
                                "reasoningText": {"text": "ONLY_REASONING_NO_FINAL_TEXT"}
                            }
                        }
                    ],
                }
            },
            "stopReason": "max_tokens",
            "ResponseMetadata": {"RequestId": "req-kimi-trunc"},
        }
    )
    client = BedrockLLMClient(
        settings=_bedrock_settings(
            bedrock_model_id="in.moonshotai.kimi-k3.1",
            bedrock_max_output_tokens=2048,
        ),
        runtime_client=stub_runtime,
    )
    with pytest.raises(BedrockInvalidResponseError) as exc_info:
        client.generate_text("Synthetic prompt")
    assert "ONLY_REASONING_NO_FINAL_TEXT" not in str(exc_info.value)


def test_india_geographic_allowlist_is_explicit_and_fails_closed() -> None:
    # Explicitly allowlisted India-geographic profile
    assert is_india_resident_bedrock_route("ap-south-1", "in.moonshotai.kimi-k3.1") is True
    assert is_india_resident_bedrock_route("ap-south-2", "in.moonshotai.kimi-k3.1") is True
    assert (
        is_india_resident_bedrock_route(
            "ap-south-1",
            "in.moonshotai.kimi-k3.1",
            destination_regions=["ap-south-1", "ap-south-2"],
        )
        is True
    )

    # Arbitrary `in.*` prefixes MUST NOT pass
    assert is_india_resident_bedrock_route("ap-south-1", "in.unverified.fake-model") is False
    assert is_india_resident_bedrock_route("ap-south-1", "in.moonshotai.kimi-k2") is False

    # Global / APAC / unknown / wrong source region MUST fail closed
    assert is_india_resident_bedrock_route("ap-south-1", "global.amazon.nova-2-lite-v1:0") is False
    assert is_india_resident_bedrock_route("ap-south-1", "apac.amazon.nova-lite-v1:0") is False
    assert is_india_resident_bedrock_route("ap-south-1", "amazon.nova-2-lite-v1:0") is False
    assert is_india_resident_bedrock_route("ap-south-1", "deepseek.v3.2") is False
    assert is_india_resident_bedrock_route("us-east-1", "in.moonshotai.kimi-k3.1") is False
    assert is_india_resident_bedrock_route("ap-south-1", "") is False

    # Missing, empty, or out-of-India destination metadata MUST fail closed
    assert (
        is_india_resident_bedrock_route(
            "ap-south-1", "in.moonshotai.kimi-k3.1", destination_regions=[]
        )
        is False
    )
    assert (
        is_india_resident_bedrock_route(
            "ap-south-1",
            "in.moonshotai.kimi-k3.1",
            destination_regions=["ap-south-1", "ap-southeast-1"],
        )
        is False
    )
    assert (
        is_india_resident_bedrock_route(
            "ap-south-1",
            "in.moonshotai.kimi-k3.1",
            destination_regions=["ap-south-1", ""],
        )
        is False
    )
