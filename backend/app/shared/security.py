"""Credential redaction, PII masking, and key-fingerprinting helpers."""

import hashlib
import re
from collections.abc import Mapping

_BEARER_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_TMS_KEY_PATTERN = re.compile(r"\btms_[A-Za-z0-9_\-]{6,}\b")
_SENSITIVE_HEADER_KEYS = frozenset({"authorization", "x-api-key", "api-key"})


def redact_sensitive_text(text: str) -> str:
    """Redact Bearer tokens and Dellivery TMS API keys from log strings."""
    masked = _BEARER_PATTERN.sub(r"\1[REDACTED]", text)
    return _TMS_KEY_PATTERN.sub("[REDACTED_TMS_KEY]", masked)


def redact_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of headers with credential values masked."""
    return {
        k: ("[REDACTED]" if k.lower() in _SENSITIVE_HEADER_KEYS else v)
        for k, v in headers.items()
    }


def mask_api_key(api_key: str) -> str:
    """Return a short non-sensitive preview of an API key for diagnostics."""
    if len(api_key) <= 8:
        return "***"
    return f"{api_key[:4]}...{api_key[-4:]}"


def hash_api_key(api_key: str) -> str:
    """Compute a deterministic SHA-256 hex digest for scoping per-key limiters."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def mask_phone(phone: str) -> str:
    """Partially mask a phone number (e.g., 9167021521 -> 91XXXXXX21)."""
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 6:
        return "XXXXXX"
    return f"{digits[:2]}{'X' * (len(digits) - 4)}{digits[-2:]}"


def hash_phone(phone: str) -> str:
    """Compute a deterministic SHA-256 hash of normalized phone digits."""
    digits = re.sub(r"\D", "", phone)
    normalized = digits[-10:] if len(digits) >= 10 else digits
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def mask_display_name(name: str) -> str:
    """Reduce a full customer name to first name + last initial (minimized PII)."""
    parts = [p for p in name.strip().split() if p]
    if not parts:
        return "Customer"
    if len(parts) == 1:
        return parts[0]
    return f"{parts[0]} {parts[-1][0]}."
