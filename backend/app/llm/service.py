"""Every model call goes through here: the cost cap, one retry, and LLMCallLog."""

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.llm.budget import budget_left, estimate_cost
from app.llm.provider import LLMError, LLMInvalidOutput, LLMProvider, UnconfiguredProvider
from app.logging import correlation_id
from app.models import LLMCallLog
from app.prompts import Prompt

logger = logging.getLogger(__name__)

ATTEMPTS = 2


class LLMFailed(Exception):
    """No usable answer after the retry. reason: unavailable, invalid_output or budget."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class CallResult[T: BaseModel]:
    output: T
    log_id: int


class LLMService:
    def __init__(
        self, provider: LLMProvider, sessionmaker: async_sessionmaker[AsyncSession]
    ) -> None:
        self.provider = provider
        # Log rows are committed in their own session, so they stay if the pipeline rolls back.
        self.sessionmaker = sessionmaker

    @property
    def model(self) -> str:
        return get_settings().llm.model

    async def call[T: BaseModel](
        self,
        *,
        purpose: str,
        prompt: Prompt,
        system: str,
        user: str,
        schema: type[T],
        conversation_id: int | None,
    ) -> CallResult[T]:
        settings = get_settings().llm
        reason = "unavailable"
        for _ in range(ATTEMPTS):
            async with self.sessionmaker() as db:
                if not await budget_left(db, datetime.now(UTC)):
                    await self._log(db, purpose, prompt, conversation_id, "budget_exceeded")
                    logger.warning("monthly LLM cost cap reached; call refused")
                    raise LLMFailed("budget")

            started = time.perf_counter()
            try:
                completion = await self.provider.complete(
                    model=settings.model,
                    system=system,
                    user=user,
                    schema=schema,
                    timeout_seconds=settings.timeout_seconds,
                )
            except LLMError as exc:
                reason = "invalid_output" if isinstance(exc, LLMInvalidOutput) else "unavailable"
                async with self.sessionmaker() as db:
                    await self._log(
                        db,
                        purpose,
                        prompt,
                        conversation_id,
                        reason,
                        error=exc.code,
                        tokens=(exc.tokens_in, exc.tokens_out),
                        started=started,
                    )
                logger.warning(
                    "LLM call failed", extra={"fields": {"purpose": purpose, "error": exc.code}}
                )
                continue

            async with self.sessionmaker() as db:
                log_id = await self._log(
                    db,
                    purpose,
                    prompt,
                    conversation_id,
                    "ok",
                    tokens=(completion.tokens_in, completion.tokens_out),
                    started=started,
                )
            return CallResult(completion.output, log_id)
        raise LLMFailed(reason)

    async def mark_blocked(self, log_id: int, codes: list[str]) -> None:
        """An answer the checks blocked. The codes only: the text is not logged here."""
        async with self.sessionmaker() as db:
            await db.execute(
                update(LLMCallLog)
                .where(LLMCallLog.id == log_id)
                .values(status="blocked", error="answer_checks: " + ",".join(sorted(set(codes))))
            )
            await db.commit()

    async def _log(
        self,
        db: AsyncSession,
        purpose: str,
        prompt: Prompt,
        conversation_id: int | None,
        status: str,
        *,
        error: str | None = None,
        tokens: tuple[int | None, int | None] = (None, None),
        started: float | None = None,
    ) -> int:
        row = LLMCallLog(
            conversation_id=conversation_id,
            purpose=purpose,
            model=self.model,
            prompt_name=prompt.name,
            prompt_version=prompt.version,
            tokens_in=tokens[0],
            tokens_out=tokens[1],
            cost_estimate=estimate_cost(*tokens),
            latency_ms=None if started is None else round((time.perf_counter() - started) * 1000),
            status=status,
            error=error,
            correlation_id=correlation_id.get(),
        )
        db.add(row)
        await db.commit()
        return row.id


@lru_cache
def get_provider() -> LLMProvider:
    settings = get_settings()
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        logger.warning("OPENAI_API_KEY is not set; every model call will hand off")
        return UnconfiguredProvider()
    from app.llm.openai_provider import OpenAIProvider

    return OpenAIProvider(settings.openai_api_key.get_secret_value())
