"""PII-safe and credential-redacting logging configuration."""

import logging

from app.shared.security import redact_sensitive_text


class RedactingFormatter(logging.Formatter):
    """Logging formatter that strips credentials and Bearer tokens from output."""

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        return redact_sensitive_text(rendered)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with credential redaction enabled."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    formatter = RedactingFormatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setFormatter(formatter)
