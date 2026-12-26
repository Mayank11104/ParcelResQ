"""Cryptographically secure opaque customer access tokens & FastAPI session auth.

Invariants:
- Raw tokens are 256-bit CSPRNG URL-safe strings (`secrets.token_urlsafe(32)`).
- Only `SHA-256(raw_token)` is stored in `conversations.customer_token_hash`.
- Tokens are bound to exactly ONE tenant and ONE conversation via unique DB hash.
- Rejected uniformly with HTTP 401 ("Session expired or invalid") on missing,
  malformed, expired, revoked, closed, or opted-out sessions (zero enumeration).
- Never accepted in URL path, query string, or logged raw.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
import secrets
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.features.conversations.models import Conversation
from app.features.conversations.state_machine import ConversationStatus, WorkflowStage
from app.shared.dependencies import _reject_query_credentials
from app.shared.security import constant_time_equals

_TOKEN_FORMAT_RE = re.compile(r"^[A-Za-z0-9_\-]{32,128}$")
_UNIFORM_UNAUTHORIZED_DETAIL = "Session expired or invalid"


@dataclass(frozen=True)
class CustomerSessionContext:
    """Verified tenant- and conversation-bound customer session (never exposes raw token)."""

    tms_key_hash: str
    conversation_id: UUID
    expires_at: datetime
    preferred_language: str
    human_takeover: bool
    workflow_stage: str


def generate_customer_access_token() -> tuple[str, str]:
    """Generate `(raw_token, sha256_hex_hash)` using CSPRNG randomness."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_customer_token(raw)


def hash_customer_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of an opaque customer token for DB lookup."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_valid_customer_token_format(raw_token: str | None) -> bool:
    return isinstance(raw_token, str) and bool(_TOKEN_FORMAT_RE.fullmatch(raw_token))


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=_UNIFORM_UNAUTHORIZED_DETAIL,
    )


async def resolve_customer_session_by_token(
    session: AsyncSession,
    raw_token: str | None,
    *,
    now: datetime | None = None,
) -> CustomerSessionContext:
    """Validate an opaque customer token strictly against persisted DB hash & expiry."""
    if not is_valid_customer_token_format(raw_token):
        raise _unauthorized()
    assert raw_token is not None

    token_hash = hash_customer_token(raw_token)
    effective_now = now or datetime.now(timezone.utc)
    if effective_now.tzinfo is None:
        effective_now = effective_now.replace(tzinfo=timezone.utc)

    row = (
        await session.execute(
            select(Conversation).where(Conversation.customer_token_hash == token_hash)
        )
    ).scalar_one_or_none()
    if row is None or not row.customer_token_hash:
        raise _unauthorized()
    if not constant_time_equals(row.customer_token_hash, token_hash):
        raise _unauthorized()

    exp = row.customer_token_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp is None or exp <= effective_now:
        raise _unauthorized()

    if row.status == ConversationStatus.RESOLVED.value or row.workflow_stage in (
        WorkflowStage.CLOSED_OPT_OUT.value,
        WorkflowStage.CLOSED_POLITE.value,
    ):
        raise _unauthorized()

    return CustomerSessionContext(
        tms_key_hash=row.tms_key_hash,
        conversation_id=row.id,
        expires_at=exp,
        preferred_language=row.preferred_language,
        human_takeover=row.human_takeover,
        workflow_stage=row.workflow_stage,
    )


async def require_customer_session(
    request: Request,
    customer_token: str | None = Header(default=None, alias="X-Customer-Token"),
    session: AsyncSession = Depends(get_db_session),
) -> CustomerSessionContext:
    """FastAPI dependency validating opaque customer token from X-Customer-Token header."""
    _reject_query_credentials(request)
    # Never accept operator/ops/webhook credentials on public customer routes
    if request.headers.get("authorization") is not None:
        raise _unauthorized()
    return await resolve_customer_session_by_token(
        session, customer_token.strip() if customer_token else None
    )
