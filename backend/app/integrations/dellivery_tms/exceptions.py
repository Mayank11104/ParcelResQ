"""Typed exceptions for the Dellivery TMS sandbox integration."""


class DelliveryTMSError(Exception):
    """Base exception for Dellivery TMS client errors."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


class TMSAuthenticationError(DelliveryTMSError):
    """Raised when the TMS returns HTTP 401 or 403."""


class TMSNotFoundError(DelliveryTMSError):
    """Raised when the requested shipment, NDR, or resource returns HTTP 404."""


class TMSValidationError(DelliveryTMSError):
    """Raised when the TMS rejects a request with HTTP 400, 409, or 422."""


class TMSRateLimitError(DelliveryTMSError):
    """Raised when the TMS returns HTTP 429 and retries are exhausted."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        status_code: int = 429,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code, error_code=error_code)
        self.retry_after = retry_after


class TMSTransientError(DelliveryTMSError):
    """Raised when 5xx or network transport errors exhaust bounded retries."""


class TMSAmbiguousWriteError(DelliveryTMSError):
    """Raised when a POST mutation outcome could not be confirmed or reconciled."""
