"""The LLM Provider layer: the only interface the rest of the code sees."""

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel


class LLMError(Exception):
    """The message is a short code, never prompt or answer content."""

    def __init__(self, code: str, tokens_in: int | None = None, tokens_out: int | None = None):
        super().__init__(code)
        self.code = code
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out


class LLMUnavailable(LLMError):
    """Timeout, network failure, rate limit or an error status from the provider."""


class LLMInvalidOutput(LLMError):
    """The answer does not match the schema, was cut off or was refused."""


@dataclass(frozen=True)
class Completion[T: BaseModel]:
    output: T
    tokens_in: int | None
    tokens_out: int | None


class LLMProvider(Protocol):
    async def complete[T: BaseModel](
        self, *, model: str, system: str, user: str, schema: type[T], timeout_seconds: float
    ) -> Completion[T]: ...


class UnconfiguredProvider:
    """Used when no API key is set. Every call fails, and the pipeline hands off."""

    async def complete[T: BaseModel](
        self, *, model: str, system: str, user: str, schema: type[T], timeout_seconds: float
    ) -> Completion[T]:
        raise LLMUnavailable("no_api_key")
