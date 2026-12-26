"""Tests for configuration, SecretStr protection, and credential redaction."""

import logging

from app.core.config import Settings
from app.core.logging import RedactingFormatter
from app.shared.security import (
    MAX_PAYMENT_LINK_LENGTH,
    InvalidPaymentLinkError,
    constant_time_equals,
    hash_api_key,
    mask_api_key,
    mask_phone,
    redact_headers,
    redact_sensitive_text,
    sanitize_optional_payment_link,
    validate_payment_link,
)

import pytest


def test_settings_secret_is_not_exposed_in_repr() -> None:
    settings = Settings(
        dellivery_tms_api_key="tms_super_secret_token_9999",
        ops_api_key="ops_super_secret_key_9999",
        webhook_ingest_secret="wh_super_secret_token_9999",
    )
    rendered = repr(settings)
    assert "tms_super_secret_token_9999" not in rendered
    assert "ops_super_secret_key_9999" not in rendered
    assert "wh_super_secret_token_9999" not in rendered


def test_redact_sensitive_text_and_headers() -> None:
    raw = (
        "Authorization: Bearer tms_abc123456789 failed with tms_xyz987654321 "
        "X-Ops-API-Key: ops_secret_123 X-Webhook-Token=wh_secret_456"
    )
    redacted = redact_sensitive_text(raw)
    assert "tms_abc123456789" not in redacted
    assert "tms_xyz987654321" not in redacted
    assert "ops_secret_123" not in redacted
    assert "wh_secret_456" not in redacted
    assert "[REDACTED]" in redacted

    headers = redact_headers(
        {
            "Authorization": "Bearer tms_abc123456789",
            "X-Ops-API-Key": "ops_secret_123",
            "X-TMS-API-Key": "tms_abc123456789",
            "X-Webhook-Token": "wh_secret_456",
            "Idempotency-Key": "prq-reattempt-123",
        }
    )
    assert headers["Authorization"] == "[REDACTED]"
    assert headers["X-Ops-API-Key"] == "[REDACTED]"
    assert headers["X-TMS-API-Key"] == "[REDACTED]"
    assert headers["X-Webhook-Token"] == "[REDACTED]"
    assert headers["Idempotency-Key"] == "prq-reattempt-123"


def test_constant_time_equals() -> None:
    assert constant_time_equals("secret-abc", "secret-abc") is True
    assert constant_time_equals("secret-abc", "secret-xyz") is False
    assert constant_time_equals("", "") is False
    assert constant_time_equals(None, "secret-abc") is False
    assert constant_time_equals("secret-abc", None) is False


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


def test_sec020_validate_payment_link_allows_https_and_rejects_unsafe_urls() -> None:
    assert validate_payment_link(None) is None

    valid_with_query = "https://pay.dellivery.example/checkout/DLV123?token=secret_abc&mode=prepaid"
    assert validate_payment_link(valid_with_query) == valid_with_query

    prefix = "https://pay.dellivery.example/"
    exact_255 = prefix + ("a" * (MAX_PAYMENT_LINK_LENGTH - len(prefix)))
    assert len(exact_255) == MAX_PAYMENT_LINK_LENGTH
    assert validate_payment_link(exact_255) == exact_255

    too_long_256 = prefix + ("a" * (MAX_PAYMENT_LINK_LENGTH + 1 - len(prefix)))
    assert len(too_long_256) == MAX_PAYMENT_LINK_LENGTH + 1

    unsafe_urls = [
        "http://pay.dellivery.example/DLV123",
        "javascript:alert(1)",
        "JAVASCRIPT:alert(document.cookie)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "",
        "   ",
        "https:///missing-host/pay",
        "https://",
        "https://:8080/pay",
        "https://pay.dellivery.example\n/pay",
        "https://user:pass@pay.dellivery.example/pay",
        "https://user@pay.dellivery.example/pay",
        "https://[::1",
        too_long_256,
    ]
    for bad in unsafe_urls:
        with pytest.raises(InvalidPaymentLinkError):
            validate_payment_link(bad)
        assert sanitize_optional_payment_link(bad) is None

    assert sanitize_optional_payment_link(valid_with_query) == valid_with_query


def test_sec020_redact_sensitive_text_masks_url_query_params() -> None:
    raw = (
        "Payment link rejected for https://pay.dellivery.example/p/99"
        "?token=super_secret_token_999&sig=hmac_abc123"
    )
    redacted = redact_sensitive_text(raw)
    assert "super_secret_token_999" not in redacted
    assert "hmac_abc123" not in redacted
    assert "https://pay.dellivery.example/p/99?[REDACTED_QUERY]" in redacted


def test_sec01_redact_sensitive_text_masks_aws_keys_and_tokens() -> None:
    sample_access_key = "AKIA" + ("1234567890ABCDEF")
    sample_temp_key = "ASIA" + ("ABCDEF1234567890")
    raw = (
        f"aws_key={sample_access_key} temp={sample_temp_key} "
        "aws_secret_access_key=fake_secret_val_999 x-amz-security-token=tok_xyz_123"
    )
    redacted = redact_sensitive_text(raw)
    assert sample_access_key not in redacted
    assert sample_temp_key not in redacted
    assert "fake_secret_val_999" not in redacted
    assert "tok_xyz_123" not in redacted
    assert "[REDACTED_AWS_KEY]" in redacted
