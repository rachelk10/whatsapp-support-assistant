"""When the bot works, and the business settings.

The secretary and the business owner: the bot's state, the manual switch, the work hours
and the exceptions. The business owner only: alert addresses and the summary time, the
knowledge base and the model's cost.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, EmailStr, Field, TypeAdapter, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import BOT_SWITCH, SCHEDULE_CHANGED, add_audit
from app.auth.deps import require_owner, require_staff
from app.bot_hours import (
    ISRAEL,
    SECRETARY_OFF_DATE,
    BotMode,
    BotReason,
    bot_status,
    exception_span,
    hours_clock,
    set_secretary_off_today,
)
from app.bot_settings import bot_setting, put_bot_setting
from app.config import get_settings
from app.db.session import get_db
from app.errors import ApiError
from app.knowledge import load_knowledge
from app.llm.budget import month_cost
from app.models import KnowledgeDocument, ScheduleException, User, WorkHours
from app.models.enums import KnowledgeStatus, ScheduleExceptionMode
from app.notifications import ADMIN_EMAIL, ALERT_EMAIL, SUMMARY_TIME
from app.pipeline.inquiries import labels
from app.routes.common import client_ip
from app.templates import return_time

router = APIRouter(tags=["bot"])

MAX_RANGES_PER_DAY = 4


async def _now(db: AsyncSession) -> datetime:
    return await db.scalar(select(func.now()))


# --- The bot's state and the manual switch ---


class StatusOut(BaseModel):
    mode: BotMode
    reason: BotReason
    active: bool
    # "The secretary is not available today" is on.
    secretary_off_today: bool
    # When the secretary is next at work, in the words the bot uses, if known.
    secretary_returns: str | None
    # The time the hours rules see (the test chat may move it), Israel time.
    now: datetime


class SwitchIn(BaseModel):
    on: bool


async def _status(db: AsyncSession) -> StatusOut:
    real = await _now(db)
    status = await bot_status(db, real)
    local = (await hours_clock(db, real)).astimezone(ISRAEL)
    switch = await bot_setting(db, SECRETARY_OFF_DATE, None)
    return StatusOut(
        mode=status.mode,
        reason=status.reason,
        active=status.active,
        secretary_off_today=switch == local.date().isoformat(),
        secretary_returns=await return_time(db, real),
        now=local,
    )


@router.get("/bot/status")
async def get_status(
    _: User = Depends(require_staff), db: AsyncSession = Depends(get_db)
) -> StatusOut:
    return await _status(db)


@router.put("/bot/secretary-off")
async def switch_secretary_off(
    body: SwitchIn,
    request: Request,
    user: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> StatusOut:
    """ "The secretary is not available today": the bot is active until the end of the day."""
    await set_secretary_off_today(db, body.on, await _now(db), user.id)
    add_audit(
        db,
        BOT_SWITCH,
        user_id=user.id,
        entity_type="secretary_off_today",
        entity_id="on" if body.on else "off",
        ip=client_ip(request),
    )
    await db.commit()
    return await _status(db)


# --- Work hours ---


class RangeIn(BaseModel):
    # As date.weekday(): Monday is 0, Sunday is 6.
    weekday: int = Field(ge=0, le=6)
    start_time: time
    end_time: time

    @model_validator(mode="after")
    def _order(self) -> "RangeIn":
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


class RangeOut(RangeIn):
    id: int


@router.get("/bot/work-hours")
async def get_work_hours(
    _: User = Depends(require_staff), db: AsyncSession = Depends(get_db)
) -> list[RangeOut]:
    rows = await db.scalars(select(WorkHours).order_by(WorkHours.weekday, WorkHours.start_time))
    return [
        RangeOut(id=r.id, weekday=r.weekday, start_time=r.start_time, end_time=r.end_time)
        for r in rows
    ]


@router.put("/bot/work-hours")
async def set_work_hours(
    body: list[RangeIn],
    request: Request,
    user: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> list[RangeOut]:
    """The whole week at once: the given ranges replace the current ones."""
    by_day: dict[int, list[RangeIn]] = {}
    for item in body:
        by_day.setdefault(item.weekday, []).append(item)
    for ranges in by_day.values():
        if len(ranges) > MAX_RANGES_PER_DAY:
            raise ApiError(422, "too_many_ranges", "Too many ranges in one day")
        ranges.sort(key=lambda r: r.start_time)
        for before, after in zip(ranges, ranges[1:], strict=False):
            if after.start_time < before.end_time:
                raise ApiError(422, "overlapping_ranges", "Ranges of one day overlap")
    await db.execute(delete(WorkHours))
    db.add_all(
        WorkHours(weekday=r.weekday, start_time=r.start_time, end_time=r.end_time) for r in body
    )
    add_audit(
        db, SCHEDULE_CHANGED, user_id=user.id, entity_type="work_hours", ip=client_ip(request)
    )
    await db.commit()
    return await get_work_hours(user, db)


# --- Exceptions ---


class ExceptionIn(BaseModel):
    """Without times, whole days. With times, one span: from date_from at time_from until
    date_to at time_to (Shabbat: Friday 16:00 until Saturday 19:30)."""

    date_from: date
    date_to: date
    time_from: time | None = None
    time_to: time | None = None
    mode: ScheduleExceptionMode
    note: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _order(self) -> "ExceptionIn":
        if self.date_to < self.date_from:
            raise ValueError("date_to must not be before date_from")
        span = exception_span(ScheduleException(**self.model_dump(exclude={"note"})))
        if span.end <= span.start:
            raise ValueError("the exception must end after it starts")
        if self.date_to - self.date_from > timedelta(days=366):
            raise ValueError("an exception may cover at most a year")
        return self


class ExceptionOut(ExceptionIn):
    id: int


def _exception_out(row: ScheduleException) -> ExceptionOut:
    return ExceptionOut(
        id=row.id,
        date_from=row.date_from,
        date_to=row.date_to,
        time_from=row.time_from,
        time_to=row.time_to,
        mode=row.mode,
        note=row.note,
    )


@router.get("/bot/exceptions")
async def list_exceptions(
    _: User = Depends(require_staff), db: AsyncSession = Depends(get_db)
) -> list[ExceptionOut]:
    """Current and future exceptions, the nearest first."""
    today = (await _now(db)).astimezone(ISRAEL).date()
    rows = await db.scalars(
        select(ScheduleException)
        .where(ScheduleException.date_to >= today - timedelta(days=1))
        .order_by(ScheduleException.date_from, ScheduleException.time_from)
    )
    return [_exception_out(row) for row in rows]


@router.post("/bot/exceptions", status_code=201)
async def add_exception(
    body: ExceptionIn,
    request: Request,
    user: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> ExceptionOut:
    note = (body.note or "").strip() or None
    row = ScheduleException(**body.model_dump(exclude={"note"}), note=note, created_by=user.id)
    db.add(row)
    await db.flush()
    add_audit(
        db,
        SCHEDULE_CHANGED,
        user_id=user.id,
        entity_type="schedule_exception",
        entity_id=row.id,
        ip=client_ip(request),
    )
    await db.commit()
    return _exception_out(row)


@router.delete("/bot/exceptions/{exception_id}", status_code=204)
async def remove_exception(
    exception_id: int,
    request: Request,
    user: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> None:
    row = await db.get(ScheduleException, exception_id)
    if row is None:
        raise ApiError(404, "not_found", "No such exception")
    await db.delete(row)
    add_audit(
        db,
        SCHEDULE_CHANGED,
        user_id=user.id,
        entity_type="schedule_exception",
        entity_id=exception_id,
        ip=client_ip(request),
    )
    await db.commit()


# --- Business settings (owner) ---


class SettingsOut(BaseModel):
    # Urgent inquiries and the daily summary.
    alert_email: str
    # Failures.
    admin_email: str
    # Israel time, "HH:MM".
    daily_summary_time: str


EMAIL = TypeAdapter(EmailStr)


class SettingsIn(BaseModel):
    """Only the given fields change. An empty address returns to the default."""

    alert_email: str | None = Field(default=None, max_length=254)
    admin_email: str | None = Field(default=None, max_length=254)
    daily_summary_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")

    @field_validator("alert_email", "admin_email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return value
        return str(EMAIL.validate_python(value.strip()))


async def _settings(db: AsyncSession) -> SettingsOut:
    alerts = get_settings().alerts
    return SettingsOut(
        alert_email=await bot_setting(db, ALERT_EMAIL, alerts.alert_email),
        admin_email=await bot_setting(db, ADMIN_EMAIL, alerts.admin_email),
        daily_summary_time=await bot_setting(db, SUMMARY_TIME, alerts.daily_summary_time),
    )


@router.get("/bot/settings")
async def get_bot_settings(
    _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> SettingsOut:
    return await _settings(db)


@router.put("/bot/settings")
async def set_bot_settings(
    body: SettingsIn, user: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> SettingsOut:
    for key, value in (
        (ALERT_EMAIL, body.alert_email),
        (ADMIN_EMAIL, body.admin_email),
        (SUMMARY_TIME, body.daily_summary_time),
    ):
        if value is not None:
            await put_bot_setting(db, key, str(value).strip() or None, user.id)
    await db.commit()
    return await _settings(db)


# --- The knowledge base (owner) ---


class KnowledgeOut(BaseModel):
    id: int
    title: str
    content: str
    category: str
    # draft or published, from the files: what the business owner approved.
    status: KnowledgeStatus
    is_dummy: bool
    hidden: bool
    valid_from: datetime | None
    valid_until: datetime | None
    # The bot reads it now.
    in_use: bool


class HiddenIn(BaseModel):
    hidden: bool


def _knowledge(document: KnowledgeDocument, used: set[int]) -> KnowledgeOut:
    return KnowledgeOut(
        id=document.id,
        title=document.title,
        content=document.content,
        category=document.category,
        status=document.status,
        is_dummy=document.is_dummy,
        hidden=document.hidden,
        valid_from=document.valid_from,
        valid_until=document.valid_until,
        in_use=document.id in used,
    )


@router.get("/knowledge")
async def list_knowledge(
    _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> list[KnowledgeOut]:
    used = {d.id for d in await load_knowledge(db)}
    documents = await db.scalars(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.deleted_at.is_(None))
        .order_by(KnowledgeDocument.category, KnowledgeDocument.id)
    )
    return [_knowledge(d, used) for d in documents]


@router.put("/knowledge/{document_id}/hidden")
async def hide_knowledge(
    document_id: int,
    body: HiddenIn,
    user: User = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeOut:
    """Take a record off the air, or bring it back. Its content and approval stay in the
    files."""
    document = await db.get(KnowledgeDocument, document_id, with_for_update=True)
    if document is None or document.deleted_at is not None:
        raise ApiError(404, "not_found", "No such record")
    document.hidden = body.hidden
    document.updated_by = user.id
    await db.commit()
    used = {d.id for d in await load_knowledge(db)}
    await db.refresh(document)
    return _knowledge(document, used)


# --- Cost (owner) and labels ---


class CostOut(BaseModel):
    # US dollars, this month in Israel time.
    month_cost: Decimal
    monthly_cap: Decimal


@router.get("/costs")
async def get_costs(
    _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> CostOut:
    return CostOut(
        month_cost=await month_cost(db, await _now(db)),
        monthly_cap=get_settings().llm.monthly_cost_cap,
    )


@router.get("/labels")
async def get_labels(_: User = Depends(require_staff)) -> dict[str, Any]:
    """Hebrew names of inquiry types, handoff reasons, details and their values."""
    return labels()
