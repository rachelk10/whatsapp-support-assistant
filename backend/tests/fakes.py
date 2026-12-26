"""A scripted LLM provider. Tests never call a real model."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.llm.provider import Completion
from app.pipeline.schemas import (
    Analysis,
    Answer,
    Extracted,
    Intent,
    Language,
    Sentiment,
    Urgency,
)


@dataclass
class Call:
    schema: str
    system: str
    user: str


@dataclass
class FakeProvider:
    """Replies are taken in order per schema; the last one repeats. An Answer that was not
    set is empty, so the fixed template is sent.

    A reply may be a model instance, an exception to raise, or a coroutine function that
    runs first (to simulate something happening while the model works) and returns either.
    """

    replies: dict[str, list[Any]] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)

    def on(self, schema: type[BaseModel], *replies: Any) -> "FakeProvider":
        self.replies[schema.__name__] = list(replies)
        return self

    async def complete[T: BaseModel](
        self, *, model: str, system: str, user: str, schema: type[T], timeout_seconds: float
    ) -> Completion[T]:
        self.calls.append(Call(schema.__name__, system, user))
        if schema is Answer and "Answer" not in self.replies:
            # No wording given: the server falls back to its fixed template.
            return Completion(Answer(found_in_knowledge=True, knowledge_ids=[], text=""), 10, 1)
        queue = self.replies[schema.__name__]
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(reply):
            reply = await reply()
        if isinstance(reply, Exception):
            raise reply
        return Completion(reply, 1000, 100)

    def count(self, schema: type[BaseModel]) -> int:
        return sum(1 for call in self.calls if call.schema == schema.__name__)


def extracted(**fields: Any) -> Extracted:
    return Extracted(**({name: None for name in Extracted.model_fields} | fields))


def analysis(intent: Intent, fields: dict[str, Any] | None = None, **changes: Any) -> Analysis:
    """An analysis result. fields: the extracted details."""
    values: dict[str, Any] = {
        "intent": intent,
        "secondary_intents": [],
        "confidence": 0.9,
        "customer_requests_human": False,
        "urgency": Urgency.NORMAL,
        "sentiment": Sentiment.NEUTRAL,
        "sensitive_content": False,
        "language": Language.HEBREW,
        "extracted": extracted(**(fields or {})),
        "customer_name": None,
        "contact_for": None,
        "separate_request": False,
        "confirmation": None,
    }
    return Analysis(**(values | changes))


def answer(text: str, ids: list[int], found: bool = True) -> Answer:
    return Answer(found_in_knowledge=found, knowledge_ids=ids, text=text)


Hook = Callable[[], Awaitable[Any]]
