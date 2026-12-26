"""Fixed customer-facing messages. Their wording is never in code."""

import re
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
    PRICE_PRESSURE = "price_pressure"
    NO_INFORMATION = "no_information"
    LLM_FAILURE = "llm_failure"
    ESCALATION = "escalation"
    ESCALATION_URGENT = "escalation_urgent"
    HANDOFF_RECORDED = "handoff_recorded"
    HANDLED_ACK = "handled_ack"
    SUMMARY_CREATED = "summary_created"
    INQUIRY_UPDATED = "inquiry_updated"
    CONFIRM_SAME_REQUEST = "confirm_same_request"
    CONFIRM_SEPARATE_REQUEST = "confirm_separate_request"
    CANCEL_CONFIRMATION = "cancel_confirmation"
    ASK_DETAIL = "ask_detail"


class TemplateError(Exception):
    pass


@lru_cache
def _defaults(path: Path) -> dict[str, str]:
    with path.open("rb") as file:
        return tomllib.load(file)


async def render(db: AsyncSession, key: TemplateKey, values: dict[str, str] | None = None) -> str:
    """The active row in message_templates, or else the default in config/templates.toml.

    {business_name} and the given values replace their placeholders. Unknown placeholders
    stay as they are.
    """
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
    # One pass and not format: braces in an edited wording or in a value cannot break it, and
    # a value that contains a placeholder is never filled in turn.
    values = {"business_name": settings.business_name, **(values or {})}
    return re.sub(r"\{(\w+)\}", lambda match: values.get(match[1], match[0]), wording)
