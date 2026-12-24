"""Tests for configuration, SecretStr protection, and credential redaction."""

import logging

from app.core.config import Settings
from app.core.logging import RedactingFormatter
from app.shared.security import (
    hash_api_key,
    mask_api_key,
    mask_phone,
    redact_headers,
    redact_sensitive_text,
)


def test_settings_secret_is_not_exposed_in_repr() -> None:
    settings = Settings(dellivery_tms_api_key="tms_super_secret_token_9999")
    rendered = repr(settings)
    assert "tms_super_secret_token_9999" not in rendered


def test_redact_sensitive_text_and_headers() -> None:
    raw = "Authorization: Bearer tms_abc123456789 failed with tms_xyz987654321"
    redacted = redact_sensitive_text(raw)
    assert "tms_abc123456789" not in redacted
    assert "tms_xyz987654321" not in redacted
    assert "[REDACTED]" in redacted

    headers = redact_headers(
        {
            "Authorization": "Bearer tms_abc123456789",
            "Idempotency-Key": "prq-reattempt-123",
        }
    )
    assert headers["Authorization"] == "[REDACTED]"
    assert headers["Idempotency-Key"] == "prq-reattempt-123"


def test_logging_formatter_redacts_secrets() -> None:
    formatter = RedactingFormatter("%(levelname)s:%(message)s")
    record = logging.LogRecord(
        name="test",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="Failed calling TMS with Bearer tms_secret_value_0001",
        args=(),
        exc_info=None,
    )
    formatted = formatter.format(record)
    assert "tms_secret_value_0001" not in formatted
    assert "[REDACTED]" in formatted


def test_key_masking_hashing_and_phone_masking() -> None:
    assert mask_api_key("tms_1234567890abcd") == "tms_...abcd"
    assert hash_api_key("tms_a") == hash_api_key("tms_a")
    assert hash_api_key("tms_a") != hash_api_key("tms_b")
    assert mask_phone("9167021521") == "91XXXXXX21"
