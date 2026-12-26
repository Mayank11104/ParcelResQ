"""Isolated LLM provider integrations (no client or network activity at import time)."""

from app.integrations.llm.bedrock_client import (
    APPROVED_INDIA_GEOGRAPHIC_DESTINATIONS,
    VERIFIED_INDIA_INFERENCE_PROFILES,
    BedrockLLMClient,
    is_india_resident_bedrock_route,
    supports_temperature,
)
from app.integrations.llm.exceptions import (
    BedrockAccessDeniedError,
    BedrockAuthenticationError,
    BedrockIntegrationError,
    BedrockInvalidResponseError,
    BedrockServiceUnavailableError,
    BedrockThrottlingError,
    BedrockTimeoutError,
    BedrockUnknownError,
    BedrockValidationError,
)
from app.integrations.llm.schemas import (
    BedrockGenerateTextRequest,
    BedrockGenerateTextResult,
)

__all__ = [
    "APPROVED_INDIA_GEOGRAPHIC_DESTINATIONS",
    "BedrockAccessDeniedError",
    "BedrockAuthenticationError",
    "BedrockGenerateTextRequest",
    "BedrockGenerateTextResult",
    "BedrockIntegrationError",
    "BedrockInvalidResponseError",
    "BedrockLLMClient",
    "BedrockServiceUnavailableError",
    "BedrockThrottlingError",
    "BedrockTimeoutError",
    "BedrockUnknownError",
    "BedrockValidationError",
    "VERIFIED_INDIA_INFERENCE_PROFILES",
    "is_india_resident_bedrock_route",
    "supports_temperature",
]
