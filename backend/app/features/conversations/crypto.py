"""Authenticated AES-256-GCM encryption for pending customer address drafts.

Security properties:
- Uses `cryptography.hazmat.primitives.ciphers.aead.AESGCM` (no custom crypto).
- Reads strictly from dedicated `ADDRESS_DRAFT_ENCRYPTION_KEY` (32 bytes decoded
  from base64url, standard base64, or 64-char hex).
- Fails closed on missing, malformed, wrong-length, or reused keys (never reuses
  JWT, database, OPS, webhook, or TMS secrets; zero plaintext fallback).
- Binds ciphertext with Associated Authenticated Data (AAD) scoped to
  `(tms_key_hash, conversation_id, pending_action_version)` so cross-tenant,
  cross-conversation, or cross-version ciphertext swapping fails tag verification.
- Format: `v1:<key_id_8hex>:<base64url(nonce_12 || ciphertext || tag_16)>`.
- Never logs plaintext addresses or key material.
"""

import base64
import binascii
import hashlib
import json
import os
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.integrations.dellivery_tms.schemas import AddressUpdateRequest
from app.shared.security import constant_time_equals

_FORMAT_VERSION = "v1"
_NONCE_BYTES = 12
_KEY_BYTES = 32
_MAX_CIPHERTEXT_CHARS = 8192


class AddressDraftEncryptionError(Exception):
    """Base error for address draft encryption/decryption failures (never leaks plaintext)."""


class AddressDraftKeyMissingError(AddressDraftEncryptionError):
    """Raised when dedicated ADDRESS_DRAFT_ENCRYPTION_KEY is missing or empty."""


class AddressDraftTamperedError(AddressDraftEncryptionError):
    """Raised when ciphertext format, version, AAD binding, or GCM tag verification fails."""


def _decode_key_bytes(raw_value: str) -> bytes:
    cleaned = raw_value.strip()
    if not cleaned:
        raise AddressDraftKeyMissingError(
            "ADDRESS_DRAFT_ENCRYPTION_KEY is not configured"
        )

    # Support 64-char hex or base64/base64url encoding of strictly 32 bytes
    if len(cleaned) == 64:
        try:
            decoded = bytes.fromhex(cleaned)
            if len(decoded) == _KEY_BYTES:
                return decoded
        except ValueError:
            pass

    padded = cleaned + ("=" * ((4 - len(cleaned) % 4) % 4))
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            decoded = decoder(padded)
            if len(decoded) == _KEY_BYTES:
                return decoded
        except (binascii.Error, ValueError):
            continue

    raise AddressDraftEncryptionError(
        "ADDRESS_DRAFT_ENCRYPTION_KEY must decode to exactly 32 bytes (hex, base64, or base64url)"
    )


def _key_id(key_bytes: bytes) -> str:
    return hashlib.sha256(b"parcelresq:addr-key-id:" + key_bytes).hexdigest()[:8]


def _build_aad(
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    pending_action_version: int,
) -> bytes:
    if not tms_key_hash or pending_action_version < 0:
        raise AddressDraftEncryptionError("Invalid AAD binding parameters")
    return (
        f"parcelresq:addr-draft:{_FORMAT_VERSION}:"
        f"{tms_key_hash}:{conversation_id}:{pending_action_version}"
    ).encode("utf-8")


def _resolve_dedicated_key(
    *,
    encryption_key: SecretStr | None = None,
    settings: Settings | None = None,
) -> bytes:
    cfg = settings
    secret_obj = encryption_key if encryption_key is not None else (
        cfg.address_draft_encryption_key if cfg is not None else None
    )
    if secret_obj is None:
        raise AddressDraftKeyMissingError(
            "ADDRESS_DRAFT_ENCRYPTION_KEY is required; plaintext address storage is forbidden"
        )
    raw_key = secret_obj.get_secret_value()
    key_bytes = _decode_key_bytes(raw_key)

    # Reject reuse of any other application secret configured in Settings
    if cfg is not None:
        raw_digest = hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()
        bytes_digest = hashlib.sha256(key_bytes).hexdigest()
        forbidden_candidates: list[str] = []
        for attr in (
            "operator_auth_secret",
            "ops_api_key",
            "webhook_ingest_secret",
            "dellivery_tms_api_key",
            "webhook_tms_api_key",
            "demo_operator_tms_api_key",
            "demo_operator_password_hash",
        ):
            val = getattr(cfg, attr, None)
            if isinstance(val, SecretStr):
                secret_val = val.get_secret_value().strip()
                if secret_val:
                    forbidden_candidates.append(secret_val)
        if cfg.database_url and cfg.database_url.strip():
            forbidden_candidates.append(cfg.database_url.strip())

        for other in forbidden_candidates:
            other_digest = hashlib.sha256(other.encode("utf-8")).hexdigest()
            if constant_time_equals(raw_digest, other_digest) or constant_time_equals(
                bytes_digest, other_digest
            ):
                raise AddressDraftEncryptionError(
                    "ADDRESS_DRAFT_ENCRYPTION_KEY must not reuse JWT, DB, OPS, webhook, or TMS secrets"
                )

    return key_bytes


def build_non_pii_address_action_payload(draft: AddressUpdateRequest) -> dict[str, object]:
    """Return non-PII metadata summary safe to store in `pending_action_payload`.

    NEVER stores raw `line1` street address or `landmark`.
    """
    return {
        "city": draft.city,
        "pincode": draft.pincode,
        "has_encrypted_draft": True,
    }


def encrypt_address_draft(
    address: AddressUpdateRequest,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    pending_action_version: int,
    encryption_key: SecretStr | None = None,
    settings: Settings | None = None,
) -> str:
    """Encrypt a validated `AddressUpdateRequest` using AES-256-GCM with scoped AAD."""
    if not isinstance(address, AddressUpdateRequest):
        raise AddressDraftEncryptionError(
            "address must be a validated AddressUpdateRequest"
        )
    key_bytes = _resolve_dedicated_key(
        encryption_key=encryption_key, settings=settings
    )
    aad = _build_aad(
        tms_key_hash=tms_key_hash,
        conversation_id=conversation_id,
        pending_action_version=pending_action_version,
    )
    plaintext = json.dumps(
        address.model_dump(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")

    nonce = os.urandom(_NONCE_BYTES)
    aesgcm = AESGCM(key_bytes)
    ct = aesgcm.encrypt(nonce, plaintext, aad)
    blob = base64.urlsafe_b64encode(nonce + ct).decode("ascii").rstrip("=")
    return f"{_FORMAT_VERSION}:{_key_id(key_bytes)}:{blob}"


def decrypt_address_draft(
    ciphertext: str,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    pending_action_version: int,
    encryption_key: SecretStr | None = None,
    settings: Settings | None = None,
) -> AddressUpdateRequest:
    """Decrypt and validate an encrypted address draft, failing closed on tamper/AAD mismatch."""
    if not isinstance(ciphertext, str) or not ciphertext.strip():
        raise AddressDraftTamperedError("Encrypted address draft is missing or empty")
    if len(ciphertext) > _MAX_CIPHERTEXT_CHARS:
        raise AddressDraftTamperedError("Encrypted address draft exceeds size limit")

    key_bytes = _resolve_dedicated_key(
        encryption_key=encryption_key, settings=settings
    )
    parts = ciphertext.split(":")
    if len(parts) != 3:
        raise AddressDraftTamperedError("Encrypted address draft format is invalid")
    version, key_id_hex, blob_b64 = parts
    if version != _FORMAT_VERSION:
        raise AddressDraftTamperedError("Unsupported address draft ciphertext version")
    if not constant_time_equals(key_id_hex, _key_id(key_bytes)):
        raise AddressDraftTamperedError("Address draft encryption key mismatch")

    padded = blob_b64 + ("=" * ((4 - len(blob_b64) % 4) % 4))
    try:
        raw_blob = base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError) as exc:
        raise AddressDraftTamperedError("Corrupt base64 address draft ciphertext") from exc

    if len(raw_blob) <= _NONCE_BYTES + 16:
        raise AddressDraftTamperedError("Address draft ciphertext is truncated")

    nonce = raw_blob[:_NONCE_BYTES]
    ct = raw_blob[_NONCE_BYTES:]
    aad = _build_aad(
        tms_key_hash=tms_key_hash,
        conversation_id=conversation_id,
        pending_action_version=pending_action_version,
    )
    aesgcm = AESGCM(key_bytes)
    try:
        plaintext = aesgcm.decrypt(nonce, ct, aad)
    except InvalidTag as exc:
        raise AddressDraftTamperedError(
            "Address draft integrity check failed (tampered ciphertext or mismatched binding)"
        ) from exc

    try:
        parsed = json.loads(plaintext.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("Decrypted payload is not an object")
        return AddressUpdateRequest.model_validate(parsed)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, ValidationError) as exc:
        raise AddressDraftTamperedError(
            "Decrypted address draft failed schema validation"
        ) from exc
