"""Sanitized exceptions for the Amazon Bedrock LLM provider integration."""


class BedrockIntegrationError(Exception):
    """Base exception for sanitized Amazon Bedrock integration failures."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str,
        retryable: bool = False,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.retryable = retryable
        self.request_id = request_id


class BedrockAuthenticationError(BedrockIntegrationError):
    """Raised when AWS SDK authentication, profile resolution, or credentials fail."""


class BedrockAccessDeniedError(BedrockIntegrationError):
    """Raised when IAM authorization denies access to the configured Bedrock model."""


class BedrockThrottlingError(BedrockIntegrationError):
    """Raised when Bedrock throttles model invocation requests."""


class BedrockValidationError(BedrockIntegrationError):
    """Raised when input validation or provider request validation fails."""


class BedrockTimeoutError(BedrockIntegrationError):
    """Raised when connect/read or model execution timeouts occur."""


class BedrockServiceUnavailableError(BedrockIntegrationError):
    """Raised when Amazon Bedrock returns a transient service unavailability error."""


class BedrockInvalidResponseError(BedrockIntegrationError):
    """Raised when the provider returns an empty or malformed Converse payload."""


class BedrockUnknownError(BedrockIntegrationError):
    """Raised for unexpected sanitized provider errors."""
