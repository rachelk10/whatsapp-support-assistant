"""Bot hours: work hours, exceptions, the manual switch, state periods and mock time."""

from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import func, select

from app.bot_hours import (
    ISRAEL,
    BotMode,
    BotReason,
    Schedule,
    bot_status,
    current_period,
    decide,
    exception_span,
    hours_clock,
    is_bot_active,
    last_closure,
    set_secretary_off_today,
)
from app.bot_settings import put_bot_setting
from app.config import get_settings
from app.models import ScheduleException, WorkHours
from app.models.enums import ScheduleExceptionMode as Mode

# 2027-01-03 is a Sunday (weekday 6). Work hours Sunday to Thursday, 9:00 to 17:00.
SUNDAY, MONDAY, FRIDAY, SATURDAY = 6, 0, 4, 5
WEEK = [(day, time(9), time(17)) for day in (SUNDAY, 0, 1, 2, 3)]


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """January 2027, Israel time."""
    return datetime(2027, 1, day, hour, minute, tzinfo=ISRAEL)


def exception(
    mode: Mode, first: date, last: date, start: time | None = None, end: time | None = None
) -> ScheduleException:
    return ScheduleException(date_from=first, date_to=last, time_from=start, time_to=end, mode=mode)


def schedule(*exceptions: ScheduleException, switch: date | None = None) -> Schedule:
    return Schedule(WEEK, [exception_span(e) for e in exceptions], switch)


# --- The rules. ---


def test_inside_work_hours_the_secretary_is_available():
    status = decide(schedule(), at(3, 10))
    assert (status.mode, status.reason, status.active) == (
        BotMode.SECRETARY_AVAILABLE,
        BotReason.WORK_HOURS,
        False,
    )


@pytest.mark.parametrize(
    ("moment", "active"),
    [(at(3, 8, 59), True), (at(3, 9), False), (at(3, 16, 59), False), (at(3, 17), True)],
)
def test_work_hours_include_the_start_and_not_the_end(moment, active):
    assert decide(schedule(), moment).active is active


def test_a_day_without_work_hours_is_bot_time():
    status = decide(schedule(), at(8, 10))  # Friday
    assert (status.mode, status.reason) == (BotMode.ACTIVE, BotReason.OUTSIDE_WORK_HOURS)


def test_no_work_hours_at_all_means_always_active():
    assert decide(Schedule([], [], None), at(3, 10)).active


def test_a_split_day_has_two_ranges():
    split = Schedule([(SUNDAY, time(9), time(13)), (SUNDAY, time(16), time(19))], [], None)
    assert not decide(split, at(3, 10)).active
    assert decide(split, at(3, 14)).active
    assert not decide(split, at(3, 17)).active


def test_a_whole_day_closed_exception_silences_the_bot():
    closed = exception(Mode.CLOSED, date(2027, 1, 9), date(2027, 1, 9))
    for moment in (at(9, 0), at(9, 12), at(9, 23, 59)):
        status = decide(schedule(closed), moment)
        assert (status.mode, status.reason) == (BotMode.CLOSED, BotReason.CLOSED)
    assert decide(schedule(closed), at(10, 0)).mode == BotMode.ACTIVE


def test_shabbat_is_one_span_from_friday_afternoon_to_saturday_night():
    shabbat = exception(Mode.CLOSED, date(2027, 1, 8), date(2027, 1, 9), time(16), time(17, 30))
    assert decide(schedule(shabbat), at(8, 15, 59)).mode == BotMode.ACTIVE
    assert decide(schedule(shabbat), at(8, 16)).mode == BotMode.CLOSED
    assert decide(schedule(shabbat), at(9, 3)).mode == BotMode.CLOSED
    assert decide(schedule(shabbat), at(9, 17, 29)).mode == BotMode.CLOSED
    assert decide(schedule(shabbat), at(9, 17, 30)).mode == BotMode.ACTIVE


def test_a_closed_exception_beats_work_hours_and_the_switch():
    holiday = exception(Mode.CLOSED, date(2027, 1, 3), date(2027, 1, 3))
    off = exception(Mode.SECRETARY_OFF, date(2027, 1, 3), date(2027, 1, 3))
    status = decide(schedule(holiday, off, switch=date(2027, 1, 3)), at(3, 10))
    assert status.mode == BotMode.CLOSED


def test_a_vacation_makes_the_bot_active_in_work_hours():
    vacation = exception(Mode.SECRETARY_OFF, date(2027, 1, 3), date(2027, 1, 5))
    for day in (3, 4, 5):
        status = decide(schedule(vacation), at(day, 10))
        assert (status.mode, status.reason) == (BotMode.ACTIVE, BotReason.SECRETARY_OFF)
    assert not decide(schedule(vacation), at(6, 10)).active


def test_a_partial_secretary_off_exception():
    doctor = exception(Mode.SECRETARY_OFF, date(2027, 1, 3), date(2027, 1, 3), time(11), time(13))
    assert not decide(schedule(doctor), at(3, 10, 59)).active
    assert decide(schedule(doctor), at(3, 11)).active
    assert not decide(schedule(doctor), at(3, 13)).active


def test_the_manual_switch_holds_until_the_end_of_the_day():
    switched = schedule(switch=date(2027, 1, 3))
    status = decide(switched, at(3, 10))
    assert (status.mode, status.reason) == (BotMode.ACTIVE, BotReason.MANUAL_SWITCH)
    assert decide(switched, at(3, 16, 59)).active
    assert not decide(switched, at(4, 10)).active


def test_daylight_saving_keeps_work_hours_in_israel_time():
    # Israel moved to summer time on 2027-03-26. 06:30 UTC is 08:30 in winter, 09:30 in summer.
    week = Schedule([(day, time(9), time(17)) for day in range(7)], [], None)
    winter = datetime(2027, 3, 25, 6, 30, tzinfo=UTC).astimezone(ISRAEL)
    summer = datetime(2027, 3, 29, 6, 30, tzinfo=UTC).astimezone(ISRAEL)
    assert decide(week, winter).active
    assert not decide(week, summer).active
    # Back to winter time on 2027-10-31: 06:30 UTC is 09:30 before and 08:30 after.
    before = datetime(2027, 10, 29, 6, 30, tzinfo=UTC).astimezone(ISRAEL)
    after = datetime(2027, 11, 1, 6, 30, tzinfo=UTC).astimezone(ISRAEL)
    assert not decide(week, before).active
    assert decide(week, after).active


# --- From the database. ---


@pytest.fixture
async def week(db) -> None:
    db.add_all(WorkHours(weekday=d, start_time=s, end_time=e) for d, s, e in WEEK)
    await db.commit()


async def test_is_bot_active_reads_work_hours_and_exceptions(db, week):
    assert not await is_bot_active(db, at(3, 10))
    assert await is_bot_active(db, at(3, 20))
    db.add(exception(Mode.CLOSED, date(2027, 1, 8), date(2027, 1, 9), time(16), time(17, 30)))
    await db.commit()
    assert (await bot_status(db, at(9, 12))).mode == BotMode.CLOSED


async def test_an_exception_that_ends_the_next_morning_is_found(db, week):
    # From Monday 22:00 until Tuesday 10:00. Tuesday is its last date, Monday its first.
    db.add(exception(Mode.SECRETARY_OFF, date(2027, 1, 4), date(2027, 1, 5), time(22), time(10)))
    await db.commit()
    assert (await bot_status(db, at(5, 9, 30))).reason == BotReason.SECRETARY_OFF
    assert not await is_bot_active(db, at(5, 10))


async def test_the_manual_switch_in_the_database(db, week):
    now = at(3, 10)
    await set_secretary_off_today(db, True, now)
    await db.commit()
    assert (await bot_status(db, now)).reason == BotReason.MANUAL_SWITCH
    assert not await is_bot_active(db, at(4, 10))
    await set_secretary_off_today(db, False, now)
    await db.commit()
    assert not await is_bot_active(db, now)


async def test_a_state_period_starts_when_the_state_changes(db, week):
    first = await current_period(db, at(3, 10))
    assert (first.mode, first.since) == (BotMode.SECRETARY_AVAILABLE, at(3, 10))
    again = await current_period(db, at(3, 12))
    assert again.since == at(3, 10)
    evening = await current_period(db, at(3, 17, 1))
    assert (evening.mode, evening.since) == (BotMode.ACTIVE, at(3, 17, 1))
    await db.commit()
    assert (await current_period(db, at(3, 23))).since == at(3, 17, 1)


async def test_the_end_of_a_closure_is_recorded(db, week):
    db.add(exception(Mode.CLOSED, date(2027, 1, 8), date(2027, 1, 9), time(16), time(17, 30)))
    await db.commit()
    await current_period(db, at(8, 15))
    await current_period(db, at(8, 16, 1))
    assert await last_closure(db) is None
    await current_period(db, at(9, 17, 31))
    assert await last_closure(db) == (at(8, 16, 1), at(9, 17, 31))


async def test_mock_time_moves_only_outside_production(db, week, monkeypatch):
    real = await db.scalar(select(func.now()))
    target = at(3, 10)
    await put_bot_setting(db, "mock_clock_offset_seconds", (target - real).total_seconds())
    await db.commit()
    assert (await bot_status(db, real)).mode == BotMode.SECRETARY_AVAILABLE
    # The mock clock moves on with the real one: eight hours later it is 18:00.
    assert (await bot_status(db, real + timedelta(hours=8))).mode == BotMode.ACTIVE
    monkeypatch.setattr(get_settings(), "environment", "prod")
    assert await hours_clock(db, real) == real
