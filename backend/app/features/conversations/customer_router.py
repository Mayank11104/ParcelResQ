"""Public customer-facing chat API router (strictly token-scoped & rate-limited).

Security invariants:
- No raw tokens in URLs, query parameters, logs, or response headers.
- Every endpoint derives `(tms_key_hash, conversation_id)` purely from the hashed
  server-side token lookup — zero client-supplied IDs or tenant overrides.
- Uniform HTTP 401 responses prevent cross-tenant/cross-conversation enumeration.
- All inbound messages route through `SecureConversationOrchestrator`.
- All confirmations route through Phase 3 `Tx2`/`Tx3` (`execute_confirmed_pending_action`).
- `BEDROCK_REQUIRE_REGIONAL_RESIDENCY` remains strictly enforced; AI fallback keeps
  customer chat usable via safe support escalation.
"""

import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.features.conversations.customer_schemas import (
    CustomerConfirmActionRequest,
    CustomerConfirmActionResponse,
    CustomerConversationContextResponse,
    CustomerMessageCreateRequest,
    CustomerMessagesListResponse,
    CustomerMessageTurnResponse,
    CustomerMessageView,
    CustomerPendingConfirmationView,
    CustomerSessionExchangeRequest,
    CustomerShipmentSafeSummary,
)
from app.features.conversations.customer_security import (
    CustomerSessionContext,
    hash_customer_token,
    require_customer_session,
    resolve_customer_session_by_token,
)
from app.features.conversations.exceptions import (
    ConfirmationRejectedError,
    ConversationConflictError,
    ConversationLeaseConflictError,
    ConversationValidationError,
    InvalidConversationTransitionError,
    StaleLeaseError,
)
from app.features.conversations.intent import BedrockIntentExtractor
from app.features.conversations.message_crypto import (
    MessageEncryptionError,
    MessageKeyMissingError,
)
from app.features.conversations.models import Conversation
from app.features.conversations.orchestrator import SecureConversationOrchestrator
from app.features.conversations.repository import (
    get_conversation_by_id,
    get_tenant_shipment_for_conversation,
)
from app.features.conversations.schemas import PendingActionConfirmationRequest
from app.features.conversations.service import ConversationService
from app.features.ndr.models import Shipment
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import DelliveryTMSClient
from app.integrations.llm import BedrockLLMClient
from app.shared.dependencies import TenantContext, _reject_query_credentials
from app.shared.rate_limit import SlidingWindowRateLimiter, hash_rate_limit_subject
from app.shared.security import sanitize_optional_payment_link

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/customer", tags=["Customer Chat"])

# Single-process customer abuse limits (--workers 1 deployment model)
_CUST_SESSION_IP_LIMITER = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)
_CUST_MSG_IP_LIMITER = SlidingWindowRateLimiter(max_requests=25, window_seconds=60.0)
_CUST_MSG_CONV_LIMITER = SlidingWindowRateLimiter(max_requests=12, window_seconds=60.0)
_CUST_CONFIRM_IP_LIMITER = SlidingWindowRateLimiter(max_requests=10, window_seconds=60.0)
_CUST_CONFIRM_CONV_LIMITER = SlidingWindowRateLimiter(max_requests=6, window_seconds=60.0)


def reset_customer_rate_limiters() -> None:
    """Reset customer endpoint rate limiters (intended strictly for isolated tests)."""
    for limiter in (
        _CUST_SESSION_IP_LIMITER,
        _CUST_MSG_IP_LIMITER,
        _CUST_MSG_CONV_LIMITER,
        _CUST_CONFIRM_IP_LIMITER,
        _CUST_CONFIRM_CONV_LIMITER,
    ):
        limiter.reset()


def _client_ip_hash(request: Request, settings: Settings) -> str:
    if settings.trust_proxy_headers:
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            return hash_rate_limit_subject(xff.split(",")[0].strip())
    raw = request.client.host if request.client and request.client.host else "unknown"
    return hash_rate_limit_subject(raw)


def _enforce_limit(limiter: SlidingWindowRateLimiter, key: str) -> None:
    allowed, retry_after = limiter.check_and_record(key)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait a moment and try again.",
            headers={"Retry-After": str(retry_after)},
        )


def _build_safe_shipment_summary(shipment: Shipment | None) -> CustomerShipmentSafeSummary | None:
    if shipment is None:
        return None
    suffix = shipment.awb[-4:] if len(shipment.awb) >= 4 else shipment.awb
    payment_summary = (
        f"Cash on Delivery (₹{shipment.cod_amount})"
        if shipment.payment_mode == "COD"
        else "Prepaid"
    )
    status_map = {
        "NDR": "Delivery attempt unsuccessful",
        "REATTEMPT_SCHEDULED": "Reattempt scheduled",
        "RTO_CONFIRMED": "Return to sender confirmed",
        "DELIVERED": "Delivered",
    }
    next_summary = None
    if shipment.next_attempt_date and shipment.next_attempt_slot:
        next_summary = f"{shipment.next_attempt_date} ({shipment.next_attempt_slot})"
    return CustomerShipmentSafeSummary(
        reference_code=f"Ref #***{suffix}",
        city_and_pincode=f"{shipment.address_city} · {shipment.address_pincode}",
        payment_summary=payment_summary,
        delivery_summary=status_map.get(shipment.delivery_status, "Delivery update pending"),
        next_attempt_summary=next_summary,
    )


def _build_pending_confirmation_view(
    conv: Conversation, *, now: datetime
) -> CustomerPendingConfirmationView | None:
    if (
        conv.workflow_stage != "awaiting_confirmation"
        or not conv.pending_action_type
        or not conv.pending_action_fingerprint
        or not isinstance(conv.pending_action_payload, dict)
        or conv.pending_action_expires_at is None
    ):
        return None
    exp = conv.pending_action_expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp <= now:
        return None

    labels = {
        "reattempt": "Reschedule delivery",
        "address": "Update delivery address",
        "prepaid": "Switch Cash on Delivery to prepaid",
        "rto": "Return parcel to sender",
    }
    action_type = conv.pending_action_type
    if action_type not in labels:
        return None
    return CustomerPendingConfirmationView(
        action_type=action_type,  # type: ignore[arg-type]
        action_version=conv.pending_action_version,
        state_version=conv.state_version,
        action_fingerprint=conv.pending_action_fingerprint,
        expires_at=exp,
        summary_label=labels[action_type],
        payload_summary=dict(conv.pending_action_payload),
    )


async def _resolve_tenant_for_customer(
    request: Request, tms_key_hash: str
) -> TenantContext | None:
    resolver = getattr(request.app.state, "tenant_resolver", None)
    if resolver is None:
        return None
    return await resolver(tms_key_hash)


def _get_tms_client(request: Request) -> DelliveryTMSClient | None:
    return getattr(request.app.state, "tms_client", None)


def get_customer_conversation_service(
    settings: Settings = Depends(get_settings),
) -> ConversationService:
    return ConversationService(settings=settings)


def get_customer_orchestrator(
    settings: Settings = Depends(get_settings),
    conv_service: ConversationService = Depends(get_customer_conversation_service),
) -> SecureConversationOrchestrator:
    llm_client = BedrockLLMClient(settings=settings)
    extractor = BedrockIntentExtractor(llm_client=llm_client, settings=settings)
    return SecureConversationOrchestrator(
        settings=settings,
        intent_extractor=extractor,
        conversation_service=conv_service,
    )


@router.post("/session", response_model=CustomerConversationContextResponse)
async def validate_customer_session(
    request: Request,
    payload: CustomerSessionExchangeRequest,
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> CustomerConversationContextResponse:
    """Validate an opaque customer token (header/body only; never URL) & return safe context."""
    _reject_query_credentials(request)
    ip_h = _client_ip_hash(request, settings)
    _enforce_limit(_CUST_SESSION_IP_LIMITER, f"cust_sess_ip:{ip_h}")

    ctx = await resolve_customer_session_by_token(session, payload.token.strip())
    conv = await get_conversation_by_id(
        session,
        tms_key_hash=ctx.tms_key_hash,
        conversation_id=ctx.conversation_id,
    )
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid",
        )
    shipment, _ = await get_tenant_shipment_for_conversation(
        session,
        tms_key_hash=ctx.tms_key_hash,
        conversation=conv,
    )
    now = datetime.now(timezone.utc)
    return CustomerConversationContextResponse(
        status=conv.status,
        workflow_stage=conv.workflow_stage,
        preferred_language=conv.preferred_language,
        human_takeover=conv.human_takeover,
        expires_at=ctx.expires_at,
        shipment=_build_safe_shipment_summary(shipment),
        pending_confirmation=_build_pending_confirmation_view(conv, now=now),
    )


@router.delete("/session")
async def revoke_own_customer_session(
    request: Request,
    customer: CustomerSessionContext = Depends(require_customer_session),
    session: AsyncSession = Depends(get_db_session),
    conv_service: ConversationService = Depends(get_customer_conversation_service),
) -> dict[str, bool]:
    """Revoke the caller's active customer session token immediately."""
    _reject_query_credentials(request)
    await conv_service.revoke_customer_session_token(
        session,
        tms_key_hash=customer.tms_key_hash,
        conversation_id=customer.conversation_id,
    )
    return {"revoked": True}


@router.get("/conversation", response_model=CustomerConversationContextResponse)
async def get_customer_conversation(
    customer: CustomerSessionContext = Depends(require_customer_session),
    session: AsyncSession = Depends(get_db_session),
) -> CustomerConversationContextResponse:
    """Return permitted, PII-minimized conversation & shipment context."""
    conv = await get_conversation_by_id(
        session,
        tms_key_hash=customer.tms_key_hash,
        conversation_id=customer.conversation_id,
    )
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid",
        )
    shipment, _ = await get_tenant_shipment_for_conversation(
        session,
        tms_key_hash=customer.tms_key_hash,
        conversation=conv,
    )
    now = datetime.now(timezone.utc)
    return CustomerConversationContextResponse(
        status=conv.status,
        workflow_stage=conv.workflow_stage,
        preferred_language=conv.preferred_language,
        human_takeover=conv.human_takeover,
        expires_at=customer.expires_at,
        shipment=_build_safe_shipment_summary(shipment),
        pending_confirmation=_build_pending_confirmation_view(conv, now=now),
    )


@router.get("/messages", response_model=CustomerMessagesListResponse)
async def list_customer_messages(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    customer: CustomerSessionContext = Depends(require_customer_session),
    session: AsyncSession = Depends(get_db_session),
    conv_service: ConversationService = Depends(get_customer_conversation_service),
) -> CustomerMessagesListResponse:
    """Return decrypted customer-visible messages (strictly zero internal notes)."""
    try:
        items, total = await conv_service.list_messages_page(
            session,
            tms_key_hash=customer.tms_key_hash,
            conversation_id=customer.conversation_id,
            limit=limit,
            offset=offset,
        )
    except (MessageKeyMissingError, MessageEncryptionError):
        logger.warning(
            "Customer message decryption unavailable conv_hash=%s",
            hash_customer_token(str(customer.conversation_id))[:12],
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Messaging service is temporarily unavailable",
        )

    views = [
        CustomerMessageView(
            id=str(m.id),
            sender_role=m.sender_role,  # type: ignore[arg-type]
            content=m.content,
            language=m.language,
            delivery_state=m.delivery_state,
            created_at=m.created_at,
        )
        for m in items
    ]
    return CustomerMessagesListResponse(
        items=views,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(views)) < total,
    )


@router.post("/messages", response_model=CustomerMessageTurnResponse)
async def submit_customer_message(
    request: Request,
    payload: CustomerMessageCreateRequest,
    customer: CustomerSessionContext = Depends(require_customer_session),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
    orchestrator: SecureConversationOrchestrator = Depends(get_customer_orchestrator),
) -> CustomerMessageTurnResponse:
    """Process one customer message strictly through SecureConversationOrchestrator."""
    ip_h = _client_ip_hash(request, settings)
    _enforce_limit(_CUST_MSG_IP_LIMITER, f"cust_msg_ip:{ip_h}")
    _enforce_limit(_CUST_MSG_CONV_LIMITER, f"cust_msg_conv:{customer.conversation_id}")

    tenant = await _resolve_tenant_for_customer(request, customer.tms_key_hash)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Messaging service is temporarily unavailable.",
        )
    tms_client = _get_tms_client(request)

    try:
        result = await orchestrator.process_customer_turn(
            session,
            tenant=tenant,
            conversation_id=customer.conversation_id,
            content=payload.content,
            language=payload.language,
            idempotency_key=payload.idempotency_key,
            tms_client=tms_client,
        )
    except (MessageKeyMissingError, MessageEncryptionError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Messaging service is temporarily unavailable",
        )
    except ConversationLeaseConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your previous message is still being processed. Please try again in a moment.",
        )
    except ConversationConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This message reference was already used with different text.",
        )
    except (ConversationValidationError, InvalidConversationTransitionError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unable to process this message right now.",
        )

    pending_view: CustomerPendingConfirmationView | None = None
    conv_after = await get_conversation_by_id(
        session,
        tms_key_hash=customer.tms_key_hash,
        conversation_id=customer.conversation_id,
    )
    now = datetime.now(timezone.utc)
    if conv_after is not None:
        pending_view = _build_pending_confirmation_view(conv_after, now=now)

    notice: str | None = None
    if result.fallback_reason == "bedrock_residency_blocked":
        notice = "Automated assistance is currently paused; a support specialist will assist you."
    elif result.fallback_reason and not result.is_stop:
        notice = "We could not complete automated review right now; our support team has been notified."
    elif result.handoff_reason == "human_takeover_active":
        notice = "A support specialist is handling your conversation and will respond shortly."

    return CustomerMessageTurnResponse(
        outcome=result.outcome,
        workflow_stage=result.workflow_stage,
        preferred_language=(
            conv_after.preferred_language if conv_after else customer.preferred_language
        ),
        human_takeover=conv_after.human_takeover if conv_after else customer.human_takeover,
        is_stop=result.is_stop,
        assistant_reply=result.response_text or None,
        pending_confirmation=pending_view,
        notice=notice,
        duplicate=result.handoff_reason == "duplicate_message",
    )


@router.post("/confirm", response_model=CustomerConfirmActionResponse)
async def confirm_pending_recovery_action(
    request: Request,
    payload: CustomerConfirmActionRequest,
    customer: CustomerSessionContext = Depends(require_customer_session),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
    conv_service: ConversationService = Depends(get_customer_conversation_service),
) -> CustomerConfirmActionResponse:
    """Explicit customer confirmation executing strictly through Phase 3 Tx2/Tx3."""
    ip_h = _client_ip_hash(request, settings)
    _enforce_limit(_CUST_CONFIRM_IP_LIMITER, f"cust_cfm_ip:{ip_h}")
    _enforce_limit(_CUST_CONFIRM_CONV_LIMITER, f"cust_cfm_conv:{customer.conversation_id}")

    tenant = await _resolve_tenant_for_customer(request, customer.tms_key_hash)
    tms_client = _get_tms_client(request)
    if tenant is None or tms_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Delivery updates are temporarily unavailable. Please try again later.",
        )

    try:
        lease = await conv_service.acquire_processing_lease(
            session,
            tms_key_hash=customer.tms_key_hash,
            conversation_id=customer.conversation_id,
        )
    except InvalidConversationTransitionError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A support specialist is handling this request or the conversation is closed.",
        )
    except ConversationLeaseConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another update is already in progress. Please wait a moment.",
        )

    try:
        exec_res = await conv_service.execute_confirmed_pending_action(
            session,
            tenant=tenant,
            conversation_id=customer.conversation_id,
            lease_id=lease.lease_id,
            lease_generation=lease.lease_generation,
            confirmation=PendingActionConfirmationRequest(
                action_type=payload.action_type,
                expected_action_version=payload.expected_action_version,
                expected_action_fingerprint=payload.expected_action_fingerprint,
                expected_state_version=payload.expected_state_version,
                canonical_payload=dict(payload.canonical_payload),
                idempotency_key=payload.idempotency_key,
            ),
            tms_client=tms_client,
            settings=settings,
        )
    except (ConfirmationRejectedError, StaleLeaseError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This confirmation is expired or no longer matches the latest request.",
        )
    except (MessageKeyMissingError, MessageEncryptionError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Delivery updates are temporarily unavailable.",
        )

    safe_link = sanitize_optional_payment_link(exec_res.payment_link)
    if exec_res.operation_status == OperationStatus.SUCCEEDED.value:
        return CustomerConfirmActionResponse(
            outcome="confirmed",
            message="Your delivery request has been confirmed with the courier.",
            workflow_stage="completed_recovery",
            payment_link=safe_link,
        )
    if exec_res.operation_status == OperationStatus.FAILED.value:
        return CustomerConfirmActionResponse(
            outcome="failed_escalated",
            message="The courier could not apply this request. Our support team will follow up.",
            workflow_stage="escalated",
            payment_link=None,
        )
    return CustomerConfirmActionResponse(
        outcome="pending_reconciliation",
        message=(
            "Your request was submitted and is being confirmed with the courier. "
            "Please do not submit it again."
        ),
        workflow_stage="awaiting_reconciliation",
        payment_link=None,
    )
