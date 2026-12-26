"""Authenticated FastAPI routes for operator conversation management."""

import logging
import math
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.features.auth.dependencies import OperatorAuthContext, require_operator_auth
from app.features.conversations.customer_schemas import (
    CustomerSessionIssueRequest,
    CustomerSessionIssueResponse,
    CustomerSessionRevokeResponse,
)
from app.features.conversations.exceptions import (
    ConversationConflictError,
    ConversationError,
    ConversationNotFoundError,
    ConversationValidationError,
    InvalidConversationTransitionError,
)
from app.features.conversations.message_crypto import (
    MessageEncryptionError,
    MessageKeyMissingError,
)
from app.features.conversations.schemas import (
    ConversationCreateApiResponse,
    ConversationDetailApiResponse,
    ConversationListApiResponse,
    ConversationMessageListApiResponse,
    ConversationNoteListApiResponse,
    ConversationNoteRecord,
    ConversationSummaryRecord,
    CreateConversationApiRequest,
    CreateInternalNoteApiRequest,
    CreateOperatorMessageApiRequest,
    EmptyStrictApiRequest,
    OperatorMessageCreateApiResponse,
)
from app.features.conversations.service import ConversationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/conversations", tags=["Conversations"])


def get_conversation_service(
    settings: Settings = Depends(get_settings),
) -> ConversationService:
    """Dependency provider returning the conversation service bound to active Settings."""
    return ConversationService(settings=settings)


def _resolve_idempotency_header(
    header_key: str | None, body_key: str | None
) -> str | None:
    h = header_key.strip() if header_key else None
    b = body_key.strip() if body_key else None
    if h and b and h != b:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header disagrees with request body idempotency_key",
        )
    return h or b


def _raise_http_for_conversation_error(exc: Exception) -> None:
    if isinstance(exc, ConversationNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ConversationConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(
        exc, (ConversationValidationError, InvalidConversationTransitionError)
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, (MessageKeyMissingError, MessageEncryptionError)):
        logger.warning("Message encryption unavailable or integrity failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Conversation message protection is unavailable",
        )
    if isinstance(exc, ConversationError):
        logger.exception("Unhandled conversation domain error")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal conversation service error",
        )
    raise exc


@router.get("", response_model=ConversationListApiResponse)
async def list_conversations(
    conv_status: str | None = Query(default=None, alias="status"),
    human_takeover: bool | None = Query(default=None),
    awb: str | None = Query(default=None, min_length=1, max_length=64),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationListApiResponse:
    """List tenant-scoped conversations bound to authenticated operator's tenant."""
    try:
        result = await service.list_conversations(
            session,
            tms_key_hash=operator.tms_key_hash,
            status=conv_status,
            human_takeover=human_takeover,
            awb=awb,
            page=page,
            per_page=per_page,
        )
        total_pages = (
            math.ceil(result.total / result.per_page) if result.total > 0 else 0
        )
        return ConversationListApiResponse(
            items=result.items,
            total=result.total,
            page=result.page,
            per_page=result.per_page,
            total_pages=total_pages,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post("", response_model=ConversationCreateApiResponse)
async def create_conversation(
    payload: CreateConversationApiRequest,
    response: Response,
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationCreateApiResponse:
    """Create or return a conversation strictly derived from a tenant NDR case."""
    try:
        conv, created = await service.create_conversation_from_ndr(
            session,
            tms_key_hash=operator.tms_key_hash,
            ndr_case_id=payload.ndr_case_id,
            preferred_language=payload.preferred_language,
        )
        response.status_code = (
            status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )
        return ConversationCreateApiResponse(**conv.model_dump(), created=created)
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.get("/{conversation_id}", response_model=ConversationDetailApiResponse)
async def get_conversation_detail(
    conversation_id: UUID,
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationDetailApiResponse:
    """Retrieve tenant-scoped conversation details without internal notes or token hashes."""
    try:
        detail = await service.get_conversation_by_id(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
        )
        return ConversationDetailApiResponse(
            **detail.conversation.model_dump(),
            shipment_context=detail.shipment_context,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.get(
    "/{conversation_id}/messages",
    response_model=ConversationMessageListApiResponse,
)
async def list_conversation_messages(
    conversation_id: UUID,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationMessageListApiResponse:
    """Retrieve chronological customer-visible messages (never includes internal notes)."""
    try:
        items, total = await service.list_messages_page(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
            limit=limit,
            offset=offset,
        )
        return ConversationMessageListApiResponse(
            items=items,
            limit=limit,
            offset=offset,
            total=total,
            has_more=(offset + len(items)) < total,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post(
    "/{conversation_id}/messages",
    response_model=OperatorMessageCreateApiResponse,
)
async def post_operator_message(
    conversation_id: UUID,
    payload: CreateOperatorMessageApiRequest,
    response: Response,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> OperatorMessageCreateApiResponse:
    """Persist an outbound operator reply initialized with delivery_state='sending'."""
    effective_key = _resolve_idempotency_header(
        idempotency_key_header, payload.idempotency_key
    )
    try:
        msg, created = await service.persist_operator_message(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
            content=payload.content,
            language=payload.language,
            idempotency_key=effective_key,
        )
        response.status_code = (
            status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )
        logger.info(
            "Operator message persisted conv_id=%s operator_id=%s created=%s",
            conversation_id,
            operator.operator_id,
            created,
        )
        return OperatorMessageCreateApiResponse(
            **msg.model_dump(),
            created=created,
            attributed_operator_id=operator.operator_id,
            attributed_operator_name=operator.display_name,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.get(
    "/{conversation_id}/notes",
    response_model=ConversationNoteListApiResponse,
)
async def list_conversation_notes(
    conversation_id: UUID,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationNoteListApiResponse:
    """Retrieve internal operator notes separately from customer messages."""
    try:
        items, total = await service.list_notes_page(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
            limit=limit,
            offset=offset,
        )
        return ConversationNoteListApiResponse(
            items=items,
            limit=limit,
            offset=offset,
            total=total,
            has_more=(offset + len(items)) < total,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post(
    "/{conversation_id}/notes",
    response_model=ConversationNoteRecord,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation_note(
    conversation_id: UUID,
    payload: CreateInternalNoteApiRequest,
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationNoteRecord:
    """Add an operator internal note attributed strictly to authenticated operator."""
    try:
        return await service.add_internal_note(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
            note=payload.note,
            author_label=operator.display_name,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post("/{conversation_id}/takeover", response_model=ConversationSummaryRecord)
async def takeover_conversation(
    conversation_id: UUID,
    _payload: EmptyStrictApiRequest | None = Body(default=None),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationSummaryRecord:
    """Transfer conversation control to authenticated human operator."""
    try:
        return await service.take_over_conversation(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
            assigned_operator=operator.display_name,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post("/{conversation_id}/release", response_model=ConversationSummaryRecord)
async def release_conversation_takeover(
    conversation_id: UUID,
    _payload: EmptyStrictApiRequest | None = Body(default=None),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationSummaryRecord:
    """Release human takeover and resume automated workflow eligibility."""
    try:
        return await service.release_human_takeover(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post("/{conversation_id}/resolve", response_model=ConversationSummaryRecord)
async def resolve_conversation(
    conversation_id: UUID,
    _payload: EmptyStrictApiRequest | None = Body(default=None),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationSummaryRecord:
    """Resolve conversation cleanly to immutable terminal status."""
    try:
        res = await service.resolve_conversation(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
        )
        logger.info(
            "audit_event=conversation_resolved conv_id=%s operator_id=%s",
            conversation_id,
            operator.operator_id,
        )
        return res
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post(
    "/{conversation_id}/cancel-pending",
    response_model=ConversationSummaryRecord,
)
async def cancel_pending_conversation_action(
    conversation_id: UUID,
    _payload: EmptyStrictApiRequest | None = Body(default=None),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
) -> ConversationSummaryRecord:
    """Safely clear an unexecuted pending confirmation action and encrypted address draft."""
    from datetime import datetime, timezone
    from app.features.conversations.repository import get_conversation_by_id
    from app.features.conversations.schemas import to_conversation_summary
    from app.features.conversations.state_machine import WorkflowStage

    conv = await get_conversation_by_id(
        session,
        tms_key_hash=operator.tms_key_hash,
        conversation_id=conversation_id,
        for_update=True,
    )
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found for tenant",
        )
    if conv.workflow_stage in (
        WorkflowStage.EXECUTING.value,
        WorkflowStage.AWAITING_RECONCILIATION.value,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot cancel while a courier update is already in progress or awaiting confirmation.",
        )
    now = datetime.now(timezone.utc)
    conv.pending_address_draft_ciphertext = None
    conv.pending_action_type = None
    conv.pending_action_fingerprint = None
    conv.pending_action_payload = None
    conv.pending_action_expires_at = None
    conv.pending_action_version = conv.pending_action_version + 1
    conv.state_version = conv.state_version + 1
    if conv.workflow_stage == WorkflowStage.AWAITING_CONFIRMATION.value:
        conv.workflow_stage = WorkflowStage.COLLECTING_DETAILS.value
    conv.updated_at = now
    await session.flush()
    await session.refresh(conv)
    summary = to_conversation_summary(conv)
    await session.commit()
    logger.info(
        "audit_event=pending_action_cancelled conv_id=%s operator_id=%s",
        conversation_id,
        operator.operator_id,
    )
    return summary


@router.post(
    "/{conversation_id}/customer-session",
    response_model=CustomerSessionIssueResponse,
)
async def issue_customer_session(
    conversation_id: UUID,
    response: Response,
    payload: CustomerSessionIssueRequest | None = Body(default=None),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> CustomerSessionIssueResponse:
    """Issue a short-lived opaque customer access token (shown once, hashed at rest)."""
    try:
        ttl = (
            payload.ttl_seconds
            if payload is not None and payload.ttl_seconds is not None
            else settings.customer_session_ttl_seconds
        )
        raw_token, expires_at = await service.issue_customer_session_token(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
            ttl_seconds=ttl,
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        logger.info(
            "audit_event=customer_session_issued conv_id=%s operator_id=%s ttl_s=%s",
            conversation_id,
            operator.operator_id,
            ttl,
        )
        return CustomerSessionIssueResponse(
            customer_token=raw_token,
            expires_at=expires_at,
            expires_in=ttl,
        )
    except Exception as exc:
        _raise_http_for_conversation_error(exc)


@router.post(
    "/{conversation_id}/customer-session/revoke",
    response_model=CustomerSessionRevokeResponse,
)
async def revoke_customer_session(
    conversation_id: UUID,
    _payload: EmptyStrictApiRequest | None = Body(default=None),
    operator: OperatorAuthContext = Depends(require_operator_auth),
    session: AsyncSession = Depends(get_db_session),
    service: ConversationService = Depends(get_conversation_service),
) -> CustomerSessionRevokeResponse:
    """Immediately revoke any active customer session token for this conversation."""
    try:
        await service.revoke_customer_session_token(
            session,
            tms_key_hash=operator.tms_key_hash,
            conversation_id=conversation_id,
        )
        logger.info(
            "audit_event=customer_session_revoked conv_id=%s operator_id=%s",
            conversation_id,
            operator.operator_id,
        )
        return CustomerSessionRevokeResponse(revoked=True)
    except Exception as exc:
        _raise_http_for_conversation_error(exc)
