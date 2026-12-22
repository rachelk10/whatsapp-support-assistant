"""Fixed customer-facing messages. Their wording is never in code."""

import tomllib
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import MessageTemplate


class TemplateKey(StrEnum):
    GREETING = "greeting"
    PRICE_RESPONSE = "price_response"
    NO_INFORMATION = "no_information"
    LLM_FAILURE = "llm_failure"
    ESCALATION = "escalation"
    ESCALATION_URGENT = "escalation_urgent"


class TemplateError(Exception):
    pass


@lru_cache
def _defaults(path: Path) -> dict[str, str]:
    with path.open("rb") as file:
        return tomllib.load(file)


async def render(db: AsyncSession, key: TemplateKey) -> str:
    """The active row in message_templates, or else the default in config/templates.toml."""
    settings = get_settings()
    wording = await db.scalar(
        select(MessageTemplate.text).where(
            MessageTemplate.key == key.value, MessageTemplate.is_active.is_(True)
        )
    )
    if wording is None:
        wording = _defaults(settings.templates_file).get(key.value)
    if not wording:
        raise TemplateError(f"no wording for template {key.value}")
    # replace and not format, so braces in an edited wording cannot break it.
    return wording.replace("{business_name}", settings.business_name)
