"""Credential redaction, PII masking, and key-fingerprinting helpers."""

import hashlib
import hmac
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

MAX_PAYMENT_LINK_LENGTH = 255


class InvalidPaymentLinkError(ValueError):
    """Raised when an external payment link fails strict HTTPS security validation."""


_BEARER_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_HEADER_SECRET_PATTERN = re.compile(
    r"((?:x-ops-api-key|x-webhook-token|x-tms-api-key|x-customer-token)\s*[:=]\s*)([^\s,;]+)",
    re.IGNORECASE,
)
_URL_QUERY_PATTERN = re.compile(
    r"(https?://[^\s?#\"'<>]+)\?[^\s#\"'<>]*",
    re.IGNORECASE,
)
_TMS_KEY_PATTERN = re.compile(r"\btms_[A-Za-z0-9_\-]{6,}\b")
_AWS_ACCESS_KEY_PATTERN = re.compile(r"\b(?:AKIA|ASIA|AROA|AIDA)[A-Z0-9]{16}\b")
_AWS_SECRET_KV_PATTERN = re.compile(
    r"((?:aws_secret_access_key|aws_session_token|x-amz-security-token|x-amz-credential)\s*[:=]\s*)([^\s,;\"']+)",
    re.IGNORECASE,
)
_SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "x-api-key",
        "api-key",
        "x-ops-api-key",
        "x-tms-api-key",
        "x-webhook-token",
        "x-customer-token",
        "x-amz-security-token",
        "x-amz-credential",
    }
)


def redact_sensitive_text(text: str) -> str:
    """Redact Bearer tokens, auth headers, URL query params, AWS keys, and TMS API keys."""
    masked = _URL_QUERY_PATTERN.sub(r"\1?[REDACTED_QUERY]", text)
    masked = _BEARER_PATTERN.sub(r"\1[REDACTED]", masked)
    masked = _HEADER_SECRET_PATTERN.sub(r"\1[REDACTED]", masked)
    masked = _AWS_SECRET_KV_PATTERN.sub(r"\1[REDACTED]", masked)
    masked = _AWS_ACCESS_KEY_PATTERN.sub("[REDACTED_AWS_KEY]", masked)
    return _TMS_KEY_PATTERN.sub("[REDACTED_TMS_KEY]", masked)


def validate_payment_link(url: str | None) -> str | None:
    """Validate that an external payment URL is an absolute HTTPS URL <= 255 chars.

    Rejects non-HTTPS schemes (http, javascript, data, file, etc.), missing hosts,
    credential-bearing URLs, control/whitespace chars, and oversized URLs.
    Returns the original HTTPS URL unmodified when valid.
    """
    if url is None:
        return None
    if not isinstance(url, str):
        raise InvalidPaymentLinkError("Payment link must be a string")
    if not url or url != url.strip():
        raise InvalidPaymentLinkError("Payment link cannot be blank or padded")
    if len(url) > MAX_PAYMENT_LINK_LENGTH:
        raise InvalidPaymentLinkError(
            f"Payment link exceeds {MAX_PAYMENT_LINK_LENGTH} character limit"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in url):
        raise InvalidPaymentLinkError("Payment link contains invalid whitespace or control characters")
    if not url.lower().startswith("https://"):
        raise InvalidPaymentLinkError("Payment link must use absolute https:// scheme")

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise InvalidPaymentLinkError("Malformed payment link URL") from exc
    if parsed.scheme.lower() != "https" or not parsed.netloc or not parsed.hostname:
        raise InvalidPaymentLinkError("Payment link must include a valid HTTPS host")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise InvalidPaymentLinkError("Credential-bearing payment links are forbidden")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise InvalidPaymentLinkError("Payment link has a malformed port") from exc

    return url


def sanitize_optional_payment_link(url: str | None) -> str | None:
    """Return validated HTTPS payment link, or None if invalid (defense-in-depth)."""
    if url is None:
        return None
    try:
        return validate_payment_link(url)
    except InvalidPaymentLinkError:
        return None


def constant_time_equals(provided: str | None, expected: str | None) -> bool:
    """Compare two non-empty secret strings in constant time."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(
        provided.encode("utf-8"),
        expected.encode("utf-8"),
    )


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
