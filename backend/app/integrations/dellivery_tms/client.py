"""Async Dellivery TMS sandbox HTTP client with rate limiting, retries, and reconciliation."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.integrations.dellivery_tms.classification import classify_tms_write_error
from app.integrations.dellivery_tms.exceptions import (
    DelliveryTMSError,
    TMSAuthenticationError,
    TMSNotFoundError,
    TMSRateLimitError,
    TMSTransientError,
    TMSValidationError,
)
from app.integrations.dellivery_tms.idempotency import generate_idempotency_key
from app.integrations.dellivery_tms.rate_limiter import PerKeyRateLimiterRegistry
from app.integrations.dellivery_tms.reconciliation import (
    WriteIntent,
    reconcile_shipment_operation,
)
from app.integrations.dellivery_tms.schemas import (
    AddressUpdateRequest,
    NdrEventItem,
    NdrListResponse,
    OptOutRequest,
    PaymentModeRequest,
    PincodeServiceabilityResponse,
    ReattemptRequest,
    RtoRequest,
    SandboxNdrCreateRequest,
    ShipmentDetail,
    ShipmentMutationResponse,
    TenantCreateRequest,
    TenantCreateResponse,
    TMSOperationResult,
    WebhookRegisterRequest,
    WebhookRegisterResponse,
)
from app.shared.enums import OperationOutcomeState, RequestPriority
from app.shared.security import (
    InvalidPaymentLinkError,
    mask_api_key,
    redact_sensitive_text,
    validate_payment_link,
)

logger = logging.getLogger(__name__)


@dataclass
class _RequestAttemptState:
    attempts: int = 0
    last_http_status: int | None = None


class DelliveryTMSClient:
    """Async client for the Dellivery TMS sandbox API.

    Single-process safety choice: Uses an in-memory PerKeyRateLimiterRegistry
    shared across concurrent tasks in one backend process (capped at 25 RPM
    below the documented 30 RPM ceiling).
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        base_url: str | None = None,
        default_api_key: str | None = None,
        rate_limiter: PerKeyRateLimiterRegistry | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        retry_base_seconds: float | None = None,
        retry_max_seconds: float | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        jitter_fn: Callable[[float, float], float] | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self._base_url = (base_url or cfg.dellivery_tms_base_url).rstrip("/")
        if default_api_key is not None:
            self._default_api_key: str | None = default_api_key
        elif cfg.dellivery_tms_api_key is not None:
            self._default_api_key = cfg.dellivery_tms_api_key.get_secret_value()
        else:
            self._default_api_key = None

        self._rate_limiter = rate_limiter or PerKeyRateLimiterRegistry(
            rpm_limit=cfg.tms_rate_limit_rpm,
            window_seconds=cfg.tms_rate_limit_window_seconds,
        )
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else cfg.tms_request_timeout_seconds
        )
        self._max_retries = max_retries if max_retries is not None else cfg.tms_max_retries
        self._retry_base_seconds = (
            retry_base_seconds
            if retry_base_seconds is not None
            else cfg.tms_retry_base_seconds
        )
        self._retry_max_seconds = (
            retry_max_seconds
            if retry_max_seconds is not None
            else cfg.tms_retry_max_seconds
        )
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._jitter_fn = jitter_fn or random.uniform
        self._owns_client = http_client is None
        self._http_client = http_client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout_seconds,
        )

    async def __aenter__(self) -> "DelliveryTMSClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the owned HTTPX client if created internally."""
        if self._owns_client:
            await self._http_client.aclose()

    def _resolve_api_key(self, api_key: str | None) -> str:
        resolved = api_key or self._default_api_key
        if not resolved:
            raise TMSAuthenticationError(
                "Dellivery TMS API key is required but not configured",
                status_code=401,
                error_code="MISSING_API_KEY",
            )
        return resolved

    def _compute_backoff(self, failure_index: int) -> float:
        ceiling = min(
            self._retry_max_seconds,
            self._retry_base_seconds * (2**failure_index),
        )
        return max(0.0, self._jitter_fn(0.0, ceiling))

    @staticmethod
    def _parse_error_response(response: httpx.Response) -> tuple[str | None, str]:
        try:
            body = response.json()
        except ValueError:
            raw = redact_sensitive_text(response.text[:300])
            return None, raw or f"HTTP {response.status_code}"

        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                code = err.get("code")
                msg = err.get("message") or f"HTTP {response.status_code}"
                return (
                    str(code) if code is not None else None,
                    redact_sensitive_text(str(msg)),
                )
            msg = body.get("message") or str(body)
            return None, redact_sensitive_text(str(msg))
        return None, redact_sensitive_text(str(body))

    @staticmethod
    def _parse_retry_after(response: httpx.Response) -> float:
        raw = response.headers.get("Retry-After")
        if raw is None:
            return 5.0
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 5.0

    async def _request_with_retries(
        self,
        method: str,
        path: str,
        *,
        api_key: str | None = None,
        require_auth: bool = True,
        priority: RequestPriority = RequestPriority.LIVE,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        tracker: _RequestAttemptState | None = None,
    ) -> httpx.Response:
        state = tracker or _RequestAttemptState()
        headers: dict[str, str] = {"Accept": "application/json"}
        resolved_key: str | None = None
        if require_auth:
            resolved_key = self._resolve_api_key(api_key)
            headers["Authorization"] = f"Bearer {resolved_key}"
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key

        transient_failures = 0
        rate_limit_waits = 0
        max_rate_limit_waits = 4

        while True:
            if resolved_key is not None:
                await self._rate_limiter.acquire(resolved_key, priority=priority)

            state.attempts += 1
            try:
                response = await self._http_client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
            except httpx.TransportError as exc:
                safe_err = redact_sensitive_text(str(exc) or exc.__class__.__name__)
                logger.warning(
                    "TMS transport error on %s %s (attempt %s, key=%s): %s",
                    method,
                    path,
                    state.attempts,
                    mask_api_key(resolved_key) if resolved_key else "none",
                    safe_err,
                )
                if transient_failures >= self._max_retries:
                    raise TMSTransientError(
                        f"TMS transport failure after {state.attempts} attempts: {safe_err}",
                        status_code=state.last_http_status,
                        error_code=exc.__class__.__name__,
                    ) from exc
                delay = self._compute_backoff(transient_failures)
                transient_failures += 1
                await self._sleep_fn(delay)
                continue

            state.last_http_status = response.status_code

            if 200 <= response.status_code < 300:
                return response

            error_code, error_msg = self._parse_error_response(response)

            if response.status_code in (401, 403):
                raise TMSAuthenticationError(
                    error_msg,
                    status_code=response.status_code,
                    error_code=error_code,
                )
            if response.status_code == 404:
                raise TMSNotFoundError(
                    error_msg,
                    status_code=404,
                    error_code=error_code,
                )
            if response.status_code in (400, 409, 422):
                raise TMSValidationError(
                    error_msg,
                    status_code=response.status_code,
                    error_code=error_code,
                )
            if response.status_code == 429:
                retry_after = self._parse_retry_after(response)
                if resolved_key is not None:
                    await self._rate_limiter.notify_rate_limited(
                        resolved_key, retry_after
                    )
                if rate_limit_waits >= max_rate_limit_waits:
                    raise TMSRateLimitError(
                        error_msg,
                        retry_after=retry_after,
                        status_code=429,
                        error_code=error_code or "RATE_LIMITED",
                    )
                rate_limit_waits += 1
                logger.warning(
                    "TMS HTTP 429 on %s %s (key=%s); honoring Retry-After=%.2fs",
                    method,
                    path,
                    mask_api_key(resolved_key) if resolved_key else "none",
                    retry_after,
                )
                continue

            if response.status_code >= 500:
                logger.warning(
                    "TMS HTTP %s on %s %s (attempt %s, key=%s)",
                    response.status_code,
                    method,
                    path,
                    state.attempts,
                    mask_api_key(resolved_key) if resolved_key else "none",
                )
                if transient_failures >= self._max_retries:
                    raise TMSTransientError(
                        error_msg,
                        status_code=response.status_code,
                        error_code=error_code or f"HTTP_{response.status_code}",
                    )
                delay = self._compute_backoff(transient_failures)
                transient_failures += 1
                await self._sleep_fn(delay)
                continue

            raise DelliveryTMSError(
                error_msg,
                status_code=response.status_code,
                error_code=error_code,
            )

    # ------------------------------------------------------------------
    # Sandbox bootstrap & utilities
    # ------------------------------------------------------------------

    async def create_sandbox_tenant(self, name: str) -> TenantCreateResponse:
        """Create an isolated Dellivery TMS sandbox tenant and API key."""
        req = TenantCreateRequest(name=name)
        resp = await self._request_with_retries(
            "POST",
            "/v1/sandbox/tenants",
            require_auth=False,
            json_body=req.model_dump(),
        )
        return TenantCreateResponse.model_validate(resp.json())

    async def create_sandbox_ndr(
        self,
        request: SandboxNdrCreateRequest,
        *,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> NdrEventItem:
        """Create a fresh NDR test record in the tenant sandbox."""
        resp = await self._request_with_retries(
            "POST",
            "/v1/sandbox/ndr",
            api_key=api_key,
            priority=priority,
            json_body=request.model_dump(exclude_none=True),
        )
        return NdrEventItem.model_validate(resp.json())

    async def register_webhook(
        self,
        url: str,
        *,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> WebhookRegisterResponse:
        """Register ParcelResQ webhook URL for ndr.created notifications."""
        req = WebhookRegisterRequest(url=url)
        resp = await self._request_with_retries(
            "POST",
            "/v1/webhooks",
            api_key=api_key,
            priority=priority,
            json_body=req.model_dump(),
        )
        return WebhookRegisterResponse.model_validate(resp.json())

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    async def get_ndr_page(
        self,
        *,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.BACKGROUND,
    ) -> NdrListResponse:
        """Fetch one page of NDR events from GET /v1/ndr."""
        resp = await self._request_with_retries(
            "GET",
            "/v1/ndr",
            api_key=api_key,
            priority=priority,
            params={"status": status, "page": page, "per_page": per_page},
        )
        return NdrListResponse.model_validate(resp.json())

    async def fetch_all_ndrs(
        self,
        *,
        status: str = "open",
        per_page: int = 50,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.BACKGROUND,
    ) -> list[NdrEventItem]:
        """Paginate through GET /v1/ndr until next_page is null."""
        items: list[NdrEventItem] = []
        seen_ids: set[str] = set()
        page = 1
        while True:
            page_resp = await self.get_ndr_page(
                status=status,
                page=page,
                per_page=per_page,
                api_key=api_key,
                priority=priority,
            )
            for item in page_resp.data:
                if item.ndr_id not in seen_ids:
                    seen_ids.add(item.ndr_id)
                    items.append(item)
            if page_resp.next_page is None or page_resp.next_page <= page:
                break
            page = page_resp.next_page
        return items

    async def get_ndr_by_awb(
        self,
        awb: str,
        *,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> NdrListResponse:
        """Fetch NDR record(s) for a single AWB via GET /v1/ndr?awb={awb}."""
        resp = await self._request_with_retries(
            "GET",
            "/v1/ndr",
            api_key=api_key,
            priority=priority,
            params={"awb": awb},
        )
        return NdrListResponse.model_validate(resp.json())

    async def get_shipment(
        self,
        awb: str,
        *,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> ShipmentDetail:
        """Fetch shipment state, address, payment mode, opt-out, and timeline."""
        resp = await self._request_with_retries(
            "GET",
            f"/v1/shipments/{awb}",
            api_key=api_key,
            priority=priority,
        )
        return ShipmentDetail.model_validate(resp.json())

    async def check_pincode(
        self,
        pincode: str,
        *,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> PincodeServiceabilityResponse:
        """Validate pincode format and delivery serviceability."""
        resp = await self._request_with_retries(
            "GET",
            f"/v1/pincodes/{pincode}",
            api_key=api_key,
            priority=priority,
        )
        return PincodeServiceabilityResponse.model_validate(resp.json())

    # ------------------------------------------------------------------
    # Write operations with Idempotency-Key & Timeline Reconciliation
    # ------------------------------------------------------------------

    async def reconcile_write(
        self,
        intent: WriteIntent,
        *,
        idempotency_key: str,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TMSOperationResult[ShipmentMutationResponse]:
        """Re-check GET /v1/shipments/{awb} for an ambiguous prior write."""
        try:
            shipment = await self.get_shipment(
                intent.awb, api_key=api_key, priority=priority
            )
        except DelliveryTMSError as exc:
            return TMSOperationResult[ShipmentMutationResponse](
                outcome_state=OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION,
                idempotency_key=idempotency_key,
                last_http_status=exc.status_code,
                error_code=exc.error_code,
                error_message=exc.message,
            )

        matched = reconcile_shipment_operation(shipment, intent)
        if matched is not None:
            return TMSOperationResult[ShipmentMutationResponse](
                outcome_state=OperationOutcomeState.CONFIRMED_SUCCESS,
                idempotency_key=idempotency_key,
                data=matched,
                reconciled_from_shipment=shipment,
                last_http_status=200,
            )

        return TMSOperationResult[ShipmentMutationResponse](
            outcome_state=OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION,
            idempotency_key=idempotency_key,
            reconciled_from_shipment=shipment,
            error_code="RECONCILIATION_NOT_FOUND",
            error_message="Intended mutation not yet reflected in TMS shipment state/timeline",
        )

    async def _execute_write(
        self,
        *,
        path: str,
        payload: dict[str, Any],
        intent: WriteIntent,
        logical_id: str,
        idempotency_key: str | None,
        api_key: str | None,
        priority: RequestPriority,
    ) -> TMSOperationResult[ShipmentMutationResponse]:
        key = idempotency_key or generate_idempotency_key(
            intent.operation_type,
            intent.awb,
            logical_id,
            payload,
        )
        tracker = _RequestAttemptState()
        try:
            resp = await self._request_with_retries(
                "POST",
                path,
                api_key=api_key,
                priority=priority,
                json_body=payload,
                idempotency_key=key,
                tracker=tracker,
            )
            parsed = ShipmentMutationResponse.model_validate(resp.json())
            if parsed.payment_link is not None:
                try:
                    validate_payment_link(parsed.payment_link)
                except InvalidPaymentLinkError:
                    return TMSOperationResult[ShipmentMutationResponse](
                        outcome_state=OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION,
                        idempotency_key=key,
                        data=None,
                        attempts=tracker.attempts,
                        last_http_status=resp.status_code,
                        error_code="INVALID_PAYMENT_LINK",
                        error_message="TMS returned an invalid or unsafe payment link; external outcome requires reconciliation",
                    )
            return TMSOperationResult[ShipmentMutationResponse](
                outcome_state=OperationOutcomeState.CONFIRMED_SUCCESS,
                idempotency_key=key,
                data=parsed,
                attempts=tracker.attempts,
                last_http_status=resp.status_code,
            )
        except DelliveryTMSError as exc:
            classification = classify_tms_write_error(
                intent.operation_type, exc.status_code, exc.error_code
            )
            if classification == OperationOutcomeState.CONFIRMED_FAILURE:
                return TMSOperationResult[ShipmentMutationResponse](
                    outcome_state=OperationOutcomeState.CONFIRMED_FAILURE,
                    idempotency_key=key,
                    attempts=tracker.attempts,
                    last_http_status=exc.status_code,
                    error_code=exc.error_code,
                    error_message=exc.message,
                )
            # Ambiguous 4xx/409, undocumented error codes, 404, 429, 5xx, timeouts,
            # and lost responses must check GET /v1/shipments/{awb} before settling.
            reconciled = await self.reconcile_write(
                intent,
                idempotency_key=key,
                api_key=api_key,
                priority=priority,
            )
            return TMSOperationResult[ShipmentMutationResponse](
                outcome_state=reconciled.outcome_state,
                idempotency_key=key,
                data=reconciled.data,
                reconciled_from_shipment=reconciled.reconciled_from_shipment,
                attempts=tracker.attempts,
                last_http_status=exc.status_code or reconciled.last_http_status,
                error_code=exc.error_code,
                error_message=exc.message,
            )

    async def schedule_reattempt(
        self,
        awb: str,
        request: ReattemptRequest,
        *,
        logical_id: str = "default",
        idempotency_key: str | None = None,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TMSOperationResult[ShipmentMutationResponse]:
        """Schedule a delivery reattempt via POST /v1/shipments/{awb}/reattempt."""
        payload = request.model_dump()
        intent = WriteIntent(
            operation_type="reattempt", awb=awb, reattempt=request
        )
        return await self._execute_write(
            path=f"/v1/shipments/{awb}/reattempt",
            payload=payload,
            intent=intent,
            logical_id=logical_id,
            idempotency_key=idempotency_key,
            api_key=api_key,
            priority=priority,
        )

    async def update_address(
        self,
        awb: str,
        request: AddressUpdateRequest,
        *,
        logical_id: str = "default",
        idempotency_key: str | None = None,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TMSOperationResult[ShipmentMutationResponse]:
        """Update shipment address via POST /v1/shipments/{awb}/address.

        Note: Does NOT automatically chain a reattempt call because verified
        sandbox behavior leaves shipment status as NDR with next_attempt=null.
        """
        payload = request.model_dump()
        intent = WriteIntent(
            operation_type="address", awb=awb, address=request
        )
        return await self._execute_write(
            path=f"/v1/shipments/{awb}/address",
            payload=payload,
            intent=intent,
            logical_id=logical_id,
            idempotency_key=idempotency_key,
            api_key=api_key,
            priority=priority,
        )

    async def switch_to_prepaid(
        self,
        awb: str,
        *,
        logical_id: str = "default",
        idempotency_key: str | None = None,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TMSOperationResult[ShipmentMutationResponse]:
        """Switch COD order to prepaid via POST /v1/shipments/{awb}/payment-mode."""
        req = PaymentModeRequest(mode="prepaid")
        payload = req.model_dump()
        intent = WriteIntent(
            operation_type="payment_mode", awb=awb, payment_mode=req
        )
        return await self._execute_write(
            path=f"/v1/shipments/{awb}/payment-mode",
            payload=payload,
            intent=intent,
            logical_id=logical_id,
            idempotency_key=idempotency_key,
            api_key=api_key,
            priority=priority,
        )

    async def confirm_rto(
        self,
        awb: str,
        request: RtoRequest,
        *,
        logical_id: str = "default",
        idempotency_key: str | None = None,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TMSOperationResult[ShipmentMutationResponse]:
        """Confirm RTO via POST /v1/shipments/{awb}/rto."""
        payload = request.model_dump()
        intent = WriteIntent(operation_type="rto", awb=awb, rto=request)
        return await self._execute_write(
            path=f"/v1/shipments/{awb}/rto",
            payload=payload,
            intent=intent,
            logical_id=logical_id,
            idempotency_key=idempotency_key,
            api_key=api_key,
            priority=priority,
        )

    async def register_opt_out(
        self,
        awb: str,
        *,
        logical_id: str = "default",
        idempotency_key: str | None = None,
        api_key: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TMSOperationResult[ShipmentMutationResponse]:
        """Register customer opt-out via POST /v1/shipments/{awb}/opt-out."""
        OptOutRequest()
        payload: dict[str, Any] = {}
        intent = WriteIntent(operation_type="opt_out", awb=awb)
        return await self._execute_write(
            path=f"/v1/shipments/{awb}/opt-out",
            payload=payload,
            intent=intent,
            logical_id=logical_id,
            idempotency_key=idempotency_key,
            api_key=api_key,
            priority=priority,
        )
