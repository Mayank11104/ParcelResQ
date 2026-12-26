"""Strict Pydantic schemas for Amazon Bedrock Runtime Converse calls."""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BedrockGenerateTextRequest(BaseModel):
    """Validated text generation request enforcing strict input and token bounds."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1)
    max_tokens: int | None = Field(default=None, ge=1)

    @field_validator("message")
    @classmethod
    def _validate_non_empty_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Input message cannot be empty")
        return value


class BedrockGenerateTextResult(BaseModel):
    """Sanitized text generation response without raw AWS payloads or headers."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=1)
    model_id: str = Field(..., min_length=1)
    stop_reason: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cache_read_input_tokens: int | None = Field(default=None, ge=0)
    cache_write_input_tokens: int | None = Field(default=None, ge=0)
    request_id: str | None = None
