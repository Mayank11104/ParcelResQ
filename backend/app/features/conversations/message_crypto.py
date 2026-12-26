"""Authenticated AES-256-GCM encryption for conversation messages at rest.

Security properties:
- Uses `cryptography.hazmat.primitives.ciphers.aead.AESGCM` (no custom crypto).
- Reads strictly from dedicated `MESSAGE_ENCRYPTION_KEY` (32 bytes decoded from
  base64url, standard base64, or 64-char hex), plus optional decrypt-only
  `MESSAGE_ENCRYPTION_PREVIOUS_KEYS` (comma-separated) for safe key rotation.
- Rejects reuse of `ADDRESS_DRAFT_ENCRYPTION_KEY`, JWT, database, OPS, webhook,
  or TMS secrets.
- Fails closed on missing/invalid/reused key when encrypting — NEVER silently
  stores new messages in plaintext.
- Envelope format: `msgenc:v1:<key_id_8hex>:<base64url(nonce_12 || ct || tag_16)>`.
- AAD binding: `parcelresq:conv-msg:v1:<tms_key_hash>:<conversation_id>:<sender_role>`,
  preventing cross-tenant, cross-conversation, or sender-role ciphertext swapping.
- Legacy plaintext records (rows without `msgenc:` prefix) remain safely readable
  with `is_legacy_plaintext=True` until migrated via a reviewed offline backfill.
- Never logs plaintext messages or encryption keys.
"""

import base64
import binascii
from dataclasses import dataclass
import hashlib
import os
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from app.core.config import Settings
from app.shared.security import constant_time_equals

ENVELOPE_PREFIX = "msgenc"
FORMAT_VERSION = "v1"
_NONCE_BYTES = 12
_KEY_BYTES = 32
_MAX_ENVELOPE_CHARS = 12288


class MessageEncryptionError(Exception):
    """Base error for message encryption/decryption (never leaks plaintext or keys)."""


class MessageKeyMissingError(MessageEncryptionError):
    """Raised when dedicated MESSAGE_ENCRYPTION_KEY is missing or empty."""


class MessageTamperedError(MessageEncryptionError):
    """Raised when envelope format, version, key ID, AAD binding, or GCM tag fails."""


@dataclass(frozen=True)
class DecryptedMessageContent:
    """Decrypted message body plus provenance flag distinguishing legacy rows."""

    plaintext: str
    is_legacy_plaintext: bool = False
    key_id: str | None = None

    def __repr__(self) -> str:
        return (
            "DecryptedMessageContent("
            f"is_legacy_plaintext={self.is_legacy_plaintext}, "
            f"key_id={self.key_id!r}, "
            f"length={len(self.plaintext)})"
        )


def _decode_key_bytes(raw_value: str) -> bytes:
    cleaned = raw_value.strip()
    if not cleaned:
        raise MessageKeyMissingError("MESSAGE_ENCRYPTION_KEY is not configured")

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

    raise MessageEncryptionError(
        "MESSAGE_ENCRYPTION_KEY must decode to exactly 32 bytes (hex, base64, or base64url)"
    )


def compute_message_key_id(key_bytes: bytes) -> str:
    """Return a non-secret 8-hex key identifier derived distinctly from key material."""
    return hashlib.sha256(b"parcelresq:msg-key-id:" + key_bytes).hexdigest()[:8]


def _build_aad(
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    sender_role: str,
) -> bytes:
    if not tms_key_hash or not sender_role:
        raise MessageEncryptionError("Invalid message AAD binding parameters")
    return (
        f"parcelresq:conv-msg:{FORMAT_VERSION}:"
        f"{tms_key_hash}:{conversation_id}:{sender_role}"
    ).encode("utf-8")


def _check_no_secret_reuse(
    raw_key: str,
    key_bytes: bytes,
    settings: Settings | None,
) -> None:
    if settings is None:
        return
    raw_digest = hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()
    bytes_digest = hashlib.sha256(key_bytes).hexdigest()
    forbidden: list[str] = []
    for attr in (
        "address_draft_encryption_key",
        "operator_auth_secret",
        "ops_api_key",
        "webhook_ingest_secret",
        "dellivery_tms_api_key",
        "webhook_tms_api_key",
        "demo_operator_tms_api_key",
        "demo_operator_password_hash",
    ):
        val = getattr(settings, attr, None)
        if isinstance(val, SecretStr):
            s = val.get_secret_value().strip()
            if s:
                forbidden.append(s)
    if settings.database_url and settings.database_url.strip():
        forbidden.append(settings.database_url.strip())

    for other in forbidden:
        other_digest = hashlib.sha256(other.encode("utf-8")).hexdigest()
        if constant_time_equals(raw_digest, other_digest) or constant_time_equals(
            bytes_digest, other_digest
        ):
            raise MessageEncryptionError(
                "MESSAGE_ENCRYPTION_KEY must not reuse address-draft, JWT, DB, OPS, webhook, or TMS secrets"
            )


def _resolve_active_key(
    *,
    encryption_key: SecretStr | None = None,
    settings: Settings | None = None,
) -> tuple[str, bytes]:
    secret_obj = encryption_key if encryption_key is not None else (
        settings.message_encryption_key if settings is not None else None
    )
    if secret_obj is None:
        raise MessageKeyMissingError(
            "MESSAGE_ENCRYPTION_KEY is required; plaintext message storage is forbidden"
        )
    raw = secret_obj.get_secret_value()
    key_bytes = _decode_key_bytes(raw)
    _check_no_secret_reuse(raw, key_bytes, settings)
    return compute_message_key_id(key_bytes), key_bytes


def _resolve_decrypt_keyring(
    *,
    encryption_key: SecretStr | None = None,
    previous_keys: SecretStr | None = None,
    settings: Settings | None = None,
) -> dict[str, bytes]:
    ring: dict[str, bytes] = {}
    active_id, active_bytes = _resolve_active_key(
        encryption_key=encryption_key, settings=settings
    )
    ring[active_id] = active_bytes

    prev_secret = previous_keys if previous_keys is not None else (
        settings.message_encryption_previous_keys if settings is not None else None
    )
    if prev_secret is not None:
        raw_list = prev_secret.get_secret_value()
        for piece in raw_list.split(","):
            cleaned = piece.strip()
            if not cleaned:
                continue
            prev_bytes = _decode_key_bytes(cleaned)
            _check_no_secret_reuse(cleaned, prev_bytes, settings)
            ring[compute_message_key_id(prev_bytes)] = prev_bytes
    return ring


def is_encrypted_message_envelope(stored_content: str) -> bool:
    """Return True when stored text carries the authenticated `msgenc:` prefix."""
    return isinstance(stored_content, str) and stored_content.startswith(
        f"{ENVELOPE_PREFIX}:"
    )


def encrypt_message_content(
    plaintext: str,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    sender_role: str,
    encryption_key: SecretStr | None = None,
    settings: Settings | None = None,
) -> str:
    """Encrypt message content with AES-256-GCM bound to tenant, conversation, and role."""
    if not isinstance(plaintext, str) or not plaintext:
        raise MessageEncryptionError("Message plaintext must be a non-empty string")
    key_id, key_bytes = _resolve_active_key(
        encryption_key=encryption_key, settings=settings
    )
    aad = _build_aad(
        tms_key_hash=tms_key_hash,
        conversation_id=conversation_id,
        sender_role=sender_role,
    )
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(key_bytes).encrypt(nonce, plaintext.encode("utf-8"), aad)
    blob = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii").rstrip("=")
    envelope = f"{ENVELOPE_PREFIX}:{FORMAT_VERSION}:{key_id}:{blob}"
    if len(envelope) > _MAX_ENVELOPE_CHARS:
        raise MessageEncryptionError(
            "Encrypted message envelope exceeds maximum stored length"
        )
    return envelope


def decrypt_message_content(
    stored_content: str,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    sender_role: str,
    encryption_key: SecretStr | None = None,
    previous_keys: SecretStr | None = None,
    settings: Settings | None = None,
    allow_legacy_plaintext: bool = True,
) -> DecryptedMessageContent:
    """Decrypt an encrypted message envelope or pass through legacy plaintext rows.

    Encrypted envelopes ALWAYS fail closed on missing keys, unknown key_id,
    tampered bytes, or mismatched tenant/conversation/role AAD.
    """
    if not isinstance(stored_content, str) or not stored_content:
        raise MessageTamperedError("Stored message content is missing or empty")

    if not is_encrypted_message_envelope(stored_content):
        if not allow_legacy_plaintext:
            raise MessageTamperedError(
                "Unencrypted legacy plaintext message rejected by policy"
            )
        return DecryptedMessageContent(
            plaintext=stored_content,
            is_legacy_plaintext=True,
            key_id=None,
        )

    parts = stored_content.split(":")
    if len(parts) != 4:
        raise MessageTamperedError("Encrypted message envelope format is invalid")
    prefix, version, key_id_hex, blob_b64 = parts
    if prefix != ENVELOPE_PREFIX or version != FORMAT_VERSION:
        raise MessageTamperedError("Unsupported encrypted message envelope version")

    keyring = _resolve_decrypt_keyring(
        encryption_key=encryption_key,
        previous_keys=previous_keys,
        settings=settings,
    )
    # Constant-time lookup across the bounded keyring
    matched_key: bytes | None = None
    for candidate_id, candidate_bytes in keyring.items():
        if constant_time_equals(key_id_hex, candidate_id):
            matched_key = candidate_bytes
    if matched_key is None:
        raise MessageTamperedError("Encrypted message key identifier is unknown")

    padded = blob_b64 + ("=" * ((4 - len(blob_b64) % 4) % 4))
    try:
        raw_blob = base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError) as exc:
        raise MessageTamperedError("Corrupt base64 message ciphertext") from exc

    if len(raw_blob) <= _NONCE_BYTES + 16:
        raise MessageTamperedError("Encrypted message ciphertext is truncated")

    nonce = raw_blob[:_NONCE_BYTES]
    ct = raw_blob[_NONCE_BYTES:]
    aad = _build_aad(
        tms_key_hash=tms_key_hash,
        conversation_id=conversation_id,
        sender_role=sender_role,
    )
    try:
        plaintext_bytes = AESGCM(matched_key).decrypt(nonce, ct, aad)
        return DecryptedMessageContent(
            plaintext=plaintext_bytes.decode("utf-8"),
            is_legacy_plaintext=False,
            key_id=key_id_hex,
        )
    except (InvalidTag, UnicodeDecodeError) as exc:
        raise MessageTamperedError(
            "Message integrity verification failed (tampered ciphertext or mismatched binding)"
        ) from exc
