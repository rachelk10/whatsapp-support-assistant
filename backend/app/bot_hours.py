"""Whether the bot may answer now. The single source of truth for bot hours.

Everything that needs the answer (processing, sending, alerts, the secretary interface) calls
bot_status or is_bot_active, and no other code looks at hours.

The bot is active when the secretary is unavailable. In order of priority:
1. A closed exception (Shabbat, a holiday): closed. Full silence.
2. A secretary_off exception, or the manual "the secretary is not available today" switch:
   active.
3. Inside the secretary's weekly WorkHours: the secretary is available, the bot is not active.
4. Otherwise: active.

All hours are Israel wall-clock time, so daylight saving changes need no special handling.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot_settings import bot_setting, put_bot_setting
from app.config import get_settings
from app.models import ScheduleException, WorkHours
from app.models.enums import ScheduleExceptionMode

logger = logging.getLogger(__name__)

ISRAEL = ZoneInfo("Asia/Jerusalem")

# bot_settings keys.
SECRETARY_OFF_DATE = "secretary_off_date"
BOT_PERIOD = "bot_period"
LAST_CLOSURE = "last_closure"
MOCK_OFFSET = "mock_clock_offset_seconds"


class BotMode(StrEnum):
    ACTIVE = "active"
    SECRETARY_AVAILABLE = "secretary_available"
    CLOSED = "closed"


class BotReason(StrEnum):
    CLOSED = "closed"
    SECRETARY_OFF = "secretary_off"
    MANUAL_SWITCH = "manual_switch"
    WORK_HOURS = "work_hours"
    OUTSIDE_WORK_HOURS = "outside_work_hours"


@dataclass(frozen=True)
class BotStatus:
    mode: BotMode
    reason: BotReason

    @property
    def active(self) -> bool:
        return self.mode == BotMode.ACTIVE


@dataclass(frozen=True)
class Span:
    """An exception from one wall-clock moment to another, end not included."""

    mode: ScheduleExceptionMode
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Schedule:
    # (weekday, start, end), weekday as date.weekday(): Monday is 0.
    work_hours: list[tuple[int, time, time]]
    exceptions: list[Span]
    secretary_off_date: date | None


def exception_span(exception: ScheduleException) -> Span:
    """Times are optional. With them, an exception is one continuous span: from date_from at
    time_from until date_to at time_to (Shabbat: Friday 16:00 until Saturday 19:30).
    Without them it covers whole days."""
    start = datetime.combine(exception.date_from, exception.time_from or time())
    if exception.time_to is None:
        end = datetime.combine(exception.date_to + timedelta(days=1), time())
    else:
        end = datetime.combine(exception.date_to, exception.time_to)
    return Span(exception.mode, start, end)


def decide(schedule: Schedule, local: datetime) -> BotStatus:
    """The bot's state at a moment in Israel time (aware, or naive wall-clock time). No
    database: the rules alone."""
    wall = local.replace(tzinfo=None)
    modes = {span.mode for span in schedule.exceptions if span.start <= wall < span.end}
    if ScheduleExceptionMode.CLOSED in modes:
        return BotStatus(BotMode.CLOSED, BotReason.CLOSED)
    if ScheduleExceptionMode.SECRETARY_OFF in modes:
        return BotStatus(BotMode.ACTIVE, BotReason.SECRETARY_OFF)
    if schedule.secretary_off_date == wall.date():
        return BotStatus(BotMode.ACTIVE, BotReason.MANUAL_SWITCH)
    for weekday, start, end in schedule.work_hours:
        if weekday == wall.weekday() and start <= wall.time() < end:
            return BotStatus(BotMode.SECRETARY_AVAILABLE, BotReason.WORK_HOURS)
    return BotStatus(BotMode.ACTIVE, BotReason.OUTSIDE_WORK_HOURS)


async def hours_clock(db: AsyncSession, now: datetime) -> datetime:
    """The time the hours rules see. Outside production the test chat may move it, to test
    hours, exceptions and Shabbat. Message timestamps always stay real."""
    if get_settings().environment != "prod":
        offset = await bot_setting(db, MOCK_OFFSET, None)
        if offset:
            return now + timedelta(seconds=offset)
    return now


async def load_schedule(db: AsyncSession, first: date, last: date) -> Schedule:
    """The rules that apply between two local dates, both included."""
    hours = await db.scalars(select(WorkHours))
    exceptions = await db.scalars(
        select(ScheduleException).where(
            ScheduleException.date_from <= last, ScheduleException.date_to >= first
        )
    )
    switch = await bot_setting(db, SECRETARY_OFF_DATE, None)
    return Schedule(
        work_hours=[(row.weekday, row.start_time, row.end_time) for row in hours],
        exceptions=[exception_span(row) for row in exceptions],
        secretary_off_date=date.fromisoformat(switch) if switch else None,
    )


async def bot_status(db: AsyncSession, now: datetime) -> BotStatus:
    local = (await hours_clock(db, now)).astimezone(ISRAEL)
    # The day before as well: a span may end on the morning after its last date.
    schedule = await load_schedule(db, local.date() - timedelta(days=1), local.date())
    return decide(schedule, local)


async def is_bot_active(db: AsyncSession, now: datetime) -> bool:
    return (await bot_status(db, now)).active


def first_available(schedule: Schedule, wall: datetime, days: int) -> datetime | None:
    """The first wall-clock moment from `wall` on, within `days`, at which the secretary is
    available. She can only become available where a rule changes: a work range starts, an
    exception ends, or a day ends (the manual switch)."""
    horizon = wall + timedelta(days=days)
    candidates = {wall, *(span.end for span in schedule.exceptions)}
    for offset in range(days + 1):
        day = wall.date() + timedelta(days=offset)
        candidates.add(datetime.combine(day, time()))
        candidates.update(
            datetime.combine(day, start)
            for weekday, start, _ in schedule.work_hours
            if weekday == day.weekday()
        )
    for moment in sorted(c for c in candidates if wall <= c <= horizon):
        if decide(schedule, moment).mode == BotMode.SECRETARY_AVAILABLE:
            return moment
    return None


async def next_secretary_time(db: AsyncSession, now: datetime, days: int) -> datetime | None:
    """When the secretary is next available, in Israel time, if within `days`. For telling
    the customer roughly when she will get back to her."""
    local = (await hours_clock(db, now)).astimezone(ISRAEL)
    schedule = await load_schedule(
        db, local.date() - timedelta(days=1), local.date() + timedelta(days=days + 1)
    )
    moment = first_available(schedule, local.replace(tzinfo=None, second=0, microsecond=0), days)
    return None if moment is None else moment.replace(tzinfo=ISRAEL)


def has_work_time(schedule: Schedule, day: date) -> bool:
    """Whether the secretary works at some moment of the day: one of its work ranges is not
    covered entirely by exceptions. The manual switch does not count: it is set on the day."""
    spans = sorted((s.start, s.end) for s in schedule.exceptions)
    for weekday, start, end in schedule.work_hours:
        if weekday != day.weekday():
            continue
        cursor, stop = datetime.combine(day, start), datetime.combine(day, end)
        for span_start, span_end in spans:
            if span_start > cursor:
                break
            cursor = max(cursor, span_end)
        if cursor < stop:
            return True
    return False


async def is_working_day(db: AsyncSession, day: date) -> bool:
    """A day on which the secretary works, for the daily summary. Until work hours are set,
    every day is."""
    schedule = await load_schedule(db, day - timedelta(days=1), day)
    if not schedule.work_hours:
        return True
    return has_work_time(schedule, day)


async def set_secretary_off_today(
    db: AsyncSession, on: bool, now: datetime, user_id: int | None = None
) -> None:
    """The manual switch. It holds until the end of the local day. The caller commits."""
    today = (await hours_clock(db, now)).astimezone(ISRAEL).date()
    await put_bot_setting(db, SECRETARY_OFF_DATE, today.isoformat() if on else None, user_id)


@dataclass(frozen=True)
class BotPeriod:
    mode: BotMode
    # Real time (not the test chat's mock time), so it compares with message timestamps.
    since: datetime


async def current_period(db: AsyncSession, now: datetime) -> BotPeriod:
    """The bot's state and since when. A change is recorded the first time it is seen, by
    the Worker's timer scan or by whoever asks first. Part of the caller's transaction.

    now: real time. It is recorded as the start of a new period."""
    status = await bot_status(db, now)
    stored = await bot_setting(db, BOT_PERIOD, None)
    if stored is not None and stored["mode"] == status.mode:
        return BotPeriod(status.mode, datetime.fromisoformat(stored["since"]))
    if stored is not None and stored["mode"] == BotMode.CLOSED:
        closure = {"start": stored["since"], "end": now.isoformat()}
        await put_bot_setting(db, LAST_CLOSURE, closure)
    await put_bot_setting(db, BOT_PERIOD, {"mode": status.mode.value, "since": now.isoformat()})
    logger.info(
        "bot state changed",
        extra={"fields": {"mode": status.mode.value, "reason": status.reason.value}},
    )
    return BotPeriod(status.mode, now)


async def last_closure(db: AsyncSession) -> tuple[datetime, datetime] | None:
    """When the last closed period started and ended (real time, as noticed)."""
    value = await bot_setting(db, LAST_CLOSURE, None)
    if not value:
        return None
    return datetime.fromisoformat(value["start"]), datetime.fromisoformat(value["end"])
