"""Fixed customer-facing messages. Their wording is never in code."""

import re
import tomllib
from datetime import datetime
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot_hours import ISRAEL, hours_clock, next_secretary_time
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
    ASK_GENERAL = "ask_general"
    ASK_GENERAL_AND_NAME = "ask_general_and_name"
    AFTER_HOURS_CHECK = "after_hours_check"
    ALREADY_ANSWERED = "already_answered"
    WHEN_TODAY = "when_today"
    WHEN_TOMORROW = "when_tomorrow"
    WHEN_WEEKDAY = "when_weekday"


# Templates that say when the secretary is back ({when}), and the general wording sent when
# that is not known (no work hours set, or more than RETURN_DAYS away).
WITH_RETURN_TIME = {
    TemplateKey.HANDLED_ACK: "handled_ack_general",
    TemplateKey.ESCALATION: "escalation_general",
    TemplateKey.ESCALATION_URGENT: "escalation_urgent_general",
}
# Further than this, a weekday name would be ambiguous.
RETURN_DAYS = 6


class TemplateError(Exception):
    pass


@lru_cache
def _defaults(path: Path) -> dict[str, str]:
    with path.open("rb") as file:
        return tomllib.load(file)


async def render(
    db: AsyncSession, key: TemplateKey | str, values: dict[str, str] | None = None
) -> str:
    """The active row in message_templates, or else the default in config/templates.toml.

    {business_name} and the given values replace their placeholders. Unknown placeholders
    stay as they are.
    """
    settings = get_settings()
    name = key.value if isinstance(key, TemplateKey) else key
    wording = await db.scalar(
        select(MessageTemplate.text).where(
            MessageTemplate.key == name, MessageTemplate.is_active.is_(True)
        )
    )
    if wording is None:
        wording = _defaults(settings.templates_file).get(name)
    if not wording or not isinstance(wording, str):
        raise TemplateError(f"no wording for template {name}")
    # One pass and not format: braces in an edited wording or in a value cannot break it, and
    # a value that contains a placeholder is never filled in turn.
    values = {"business_name": settings.business_name, **(values or {})}
    return re.sub(r"\{(\w+)\}", lambda match: values.get(match[1], match[0]), wording)


async def return_time(db: AsyncSession, now: datetime) -> str | None:
    """Roughly when the secretary is back, in words: "מחר ב-9:00". None when unknown.
    A fact from the work hours, not a promise of when she will answer."""
    at = await next_secretary_time(db, now, RETURN_DAYS)
    if at is None:
        return None
    today = (await hours_clock(db, now)).astimezone(ISRAEL).date()
    days = (at.date() - today).days
    key = {0: TemplateKey.WHEN_TODAY, 1: TemplateKey.WHEN_TOMORROW}.get(
        days, TemplateKey.WHEN_WEEKDAY
    )
    # Listed from Sunday; date.weekday() counts from Monday.
    names = _defaults(get_settings().templates_file)["weekday_names"]
    values = {"time": f"{at.hour}:{at.minute:02d}", "day": names[(at.weekday() + 1) % 7]}
    return await render(db, key, values)


async def render_with_return_time(
    db: AsyncSession, key: TemplateKey, values: dict[str, str], when: str | None
) -> str:
    """A template that may say when the secretary is back. Without `when`, its general
    wording."""
    general = WITH_RETURN_TIME.get(key)
    if general is None:
        return await render(db, key, values)
    if when is None:
        return await render(db, general, values)
    return await render(db, key, {**values, "when": when})
