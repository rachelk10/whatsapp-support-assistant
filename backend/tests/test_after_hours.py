"""Stage 5: behavior by bot hours. Messages that waited, handled_ack per period, the
secretary's return time, alerts in a closure, the daily summary on working days."""

from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import func, select, update

from app.bot_hours import (
    ISRAEL,
    LAST_CLOSURE,
    MOCK_OFFSET,
    Schedule,
    current_period,
    exception_span,
    first_available,
)
from app.bot_settings import put_bot_setting
from app.config import get_settings
from app.inbox import (
    RECEIVED_MODE,
    record_secretary_message,
    release_idle_handling,
    set_human_handling,
)
from app.models import Conversation, Customer, Message, Notification, ScheduleException, WorkHours
from app.models.enums import (
    HandoffReason,
    InquiryType,
    NotificationKind,
    NotificationStatus,
    ProcessingStatus,
    ScheduleExceptionMode,
)
from app.notifications import Failure, queue_failure_alert, schedule_daily_summary
from app.pipeline.schemas import Analysis, Answer, Intent
from app.templates import TemplateKey, return_time
from tests import test_handoff, test_pipeline
from tests.fakes import analysis, answer
from tests.test_handoff import deliver, israel, new_bot_period, notifications
from tests.test_pipeline import (
    bot_texts,
    conversation_of,
    inbound,
    inquiries,
    run,
    send,
    sent_texts,
    template,
)

pytestmark = pytest.mark.usefixtures("no_debounce")

customer = test_pipeline.customer
mail = test_handoff.mail

WEEK = [(day, time(9), time(17)) for day in (6, 0, 1, 2, 3)]  # Sunday to Thursday


async def now_of(db) -> datetime:
    return await db.scalar(select(func.now()))


async def scan(db) -> None:
    """The Worker's timer scan notices the bot's state."""
    await current_period(db, await now_of(db))
    await db.commit()


async def waiting(db, customer, text: str, hours_ago: float, mode: str = "secretary_available"):
    """A message that arrived while the bot was not active, some time ago."""
    message = await send(customer, text)
    await db.execute(
        update(Message)
        .where(Message.id == message.id)
        .values(
            created_at=func.now() - timedelta(hours=hours_ago),
            extra={RECEIVED_MODE: mode},
        )
    )
    await db.commit()
    return message


# --- Messages that waited ---


async def test_a_message_on_a_closed_day_waits_then_gets_the_check(db, llm, fake, customer):
    today = (await now_of(db)).astimezone(ISRAEL).date()
    closed = ScheduleException(date_from=today, date_to=today, mode=ScheduleExceptionMode.CLOSED)
    db.add(closed)
    await db.commit()
    await scan(db)
    await send(customer, "מה שעות הפתיחה?")
    await run(llm)
    assert await sent_texts(db) == []
    (message,) = await inbound(db)
    assert message.extra[RECEIVED_MODE] == "closed"

    await db.delete(closed)
    await db.commit()
    await run(llm)
    # Only the check, instead of the greeting, and the model is not called.
    assert await sent_texts(db) == [await template(db, TemplateKey.AFTER_HOURS_CHECK)]
    assert fake.calls == []
    assert (await inbound(db))[0].processing_status == ProcessingStatus.PENDING
    await run(llm)
    assert len(await sent_texts(db)) == 1


async def test_her_reply_is_processed_with_the_messages_that_waited(db, llm, fake, customer):
    await waiting(db, customer, "רציתי לשאול על פאה", hours_ago=3)
    await run(llm)
    fake.on(Analysis, analysis(Intent.GREETING_OR_OFFTOPIC))
    fake.on(Answer, answer("בשמחה, במה אפשר לעזור?", []))
    await send(customer, "לא קיבלתי")
    await run(llm)

    user = fake.calls[0].user
    assert "(written earlier, while no one answered)\nרציתי לשאול על פאה" in user
    assert "already got an answer)\nלא קיבלתי" in user
    assert [m.processing_status for m in await inbound(db)] == [ProcessingStatus.DONE] * 2
    texts = await sent_texts(db)
    assert texts[-1] == "בשמחה, במה אפשר לעזור?"  # no greeting: the check introduced the bot


async def test_she_already_got_an_answer(db, llm, fake, customer):
    await waiting(db, customer, "מתי אתם פתוחים?", hours_ago=2)
    await run(llm)
    fake.on(Analysis, analysis(Intent.ALREADY_ANSWERED))
    await send(customer, "כן, המזכירה כבר ענתה לי")
    await run(llm)
    assert (await sent_texts(db))[-1] == await template(db, TemplateKey.ALREADY_ANSWERED)
    assert await inquiries(db) == []
    assert (await conversation_of(db)).human_handling is False


async def test_already_answered_without_the_check_is_not_a_thank_you(db, llm, fake, customer):
    fake.on(Analysis, analysis(Intent.ALREADY_ANSWERED))
    await send(customer, "כבר קיבלתי תשובה")
    await run(llm)
    thanks = await template(db, TemplateKey.ALREADY_ANSWERED)
    assert thanks not in await bot_texts(db)


async def test_a_message_that_waited_too_long_goes_to_the_secretary_unanswered(
    db, llm, fake, customer
):
    await waiting(db, customer, "רציתי להזמין פאה", hours_ago=25)
    await run(llm)
    assert await sent_texts(db) == []
    assert fake.calls == []
    (inquiry,) = await inquiries(db)
    assert (inquiry.type, inquiry.handoff_reason) == (InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE)
    assert inquiry.details["fields"]["issue_description"] == "רציתי להזמין פאה"
    assert "24" in inquiry.summary
    (message,) = await inbound(db)
    assert (message.processing_status, message.extra["skip_reason"]) == (
        ProcessingStatus.SKIPPED,
        "too_old",
    )
    assert (await conversation_of(db)).awaiting_human is True


async def test_a_new_message_with_old_ones_is_answered(db, llm, fake, customer):
    await waiting(db, customer, "שאלה מלפני יומיים", hours_ago=48)
    fake.on(Analysis, analysis(Intent.GREETING_OR_OFFTOPIC))
    fake.on(Answer, answer("שלום, במה אפשר לעזור?", []))
    await send(customer, "שלום?")
    await run(llm)
    assert len(await inquiries(db)) == 1
    assert "שלום?" in fake.calls[0].user
    assert "שאלה מלפני יומיים" not in fake.calls[0].user.split("<customer_messages>")[1]


async def test_a_closed_day_is_not_counted_in_the_age(db, llm, fake, customer):
    now = await now_of(db)
    closure = {
        "start": (now - timedelta(hours=40)).isoformat(),
        "end": (now - timedelta(hours=2)).isoformat(),
    }
    await put_bot_setting(db, LAST_CLOSURE, closure)
    await db.commit()
    await waiting(db, customer, "שאלה משבת", hours_ago=30, mode="closed")
    await run(llm)
    assert await sent_texts(db) == [await template(db, TemplateKey.AFTER_HOURS_CHECK)]
    assert await inquiries(db) == []


async def test_in_human_handling_she_gets_handled_ack_and_no_check(db, llm, fake, customer):
    customer_id = customer.id
    await waiting(db, customer, "שלום", hours_ago=1)
    await record_secretary_message(db, await conversation_of(db), "היי, כאן המזכירה")
    await send(await db.get(Customer, customer_id), "עוד שאלה")
    await run(llm)
    assert await bot_texts(db) == [await template(db, TemplateKey.HANDLED_ACK)]


async def test_no_handled_ack_in_the_period_she_pressed_im_handling_it(db, llm, fake, customer):
    # The secretary pressed "I'm handling it": the customer is not told that the secretary
    # will get back to her, neither for what she wrote before nor after the press.
    customer_id = customer.id
    await send(customer, "שלום")
    await set_human_handling(db, await conversation_of(db), True)
    await run(llm)
    await send(await db.get(Customer, customer_id), "עוד שאלה")
    await run(llm)
    assert await bot_texts(db) == []
    assert fake.calls == []

    # The next time the bot is active, she is told once.
    await new_bot_period(db)
    await send(await db.get(Customer, customer_id), "הלו?")
    await run(llm)
    assert await bot_texts(db) == [await template(db, TemplateKey.HANDLED_ACK)]


async def test_the_check_is_sent_once_in_a_period(db, llm, fake, customer):
    await waiting(db, customer, "שלום", hours_ago=1)
    await run(llm)
    await waiting(db, customer, "עוד הודעה", hours_ago=0.5)
    await run(llm)
    # A message saved "earlier" than the check does not wake the conversation.
    assert len(await sent_texts(db)) == 1


# --- When the secretary is back ---


def schedule(*exceptions: ScheduleException, switch: date | None = None) -> Schedule:
    return Schedule(WEEK, [exception_span(e) for e in exceptions], switch)


def wall(day: int, hour: int, minute: int = 0) -> datetime:
    """January 2027. The 3rd is a Sunday."""
    return datetime(2027, 1, day, hour, minute)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (wall(3, 8), wall(3, 9)),  # Sunday morning: today
        (wall(3, 20), wall(4, 9)),  # Sunday evening: tomorrow
        (wall(7, 18), wall(10, 9)),  # Thursday evening: Sunday
        (wall(9, 12), wall(10, 9)),  # Saturday
    ],
)
def test_the_next_time_the_secretary_is_available(moment, expected):
    assert first_available(schedule(), moment, 6) == expected


def test_exceptions_and_the_switch_move_the_return_time():
    vacation = ScheduleException(
        date_from=date(2027, 1, 4), date_to=date(2027, 1, 4), mode=ScheduleExceptionMode.CLOSED
    )
    assert first_available(schedule(vacation), wall(3, 20), 6) == wall(5, 9)
    doctor = ScheduleException(
        date_from=date(2027, 1, 3),
        date_to=date(2027, 1, 3),
        time_from=time(8),
        time_to=time(12, 30),
        mode=ScheduleExceptionMode.SECRETARY_OFF,
    )
    assert first_available(schedule(doctor), wall(3, 10), 6) == wall(3, 12, 30)
    assert first_available(schedule(switch=date(2027, 1, 3)), wall(3, 10), 6) == wall(4, 9)


def test_no_work_hours_no_return_time():
    assert first_available(Schedule([], [], None), wall(3, 10), 6) is None


async def mock_clock(db, moment: datetime) -> None:
    offset = (moment.replace(tzinfo=ISRAEL) - await now_of(db)).total_seconds()
    await put_bot_setting(db, MOCK_OFFSET, offset)
    await db.commit()


@pytest.fixture
async def week(db) -> None:
    db.add_all(WorkHours(weekday=d, start_time=s, end_time=e) for d, s, e in WEEK)
    await db.commit()


@pytest.mark.parametrize(
    ("moment", "words"),
    [(wall(3, 7), "היום ב-9:00"), (wall(3, 20), "מחר ב-9:00"), (wall(7, 18), "ביום ראשון ב-9:00")],
)
async def test_the_return_time_in_words(db, week, moment, words):
    await mock_clock(db, moment)
    assert await return_time(db, await now_of(db)) == words


async def test_handled_ack_says_when_the_secretary_is_back(db, llm, fake, customer, week):
    await mock_clock(db, wall(3, 20))
    customer_id = customer.id
    await send(customer, "שלום")
    await record_secretary_message(db, await conversation_of(db), "היי, כאן המזכירה")
    await run(llm)
    await send(await db.get(Customer, customer_id), "עוד שאלה")
    await run(llm)
    expected = "הפנייה שלך אצל המזכירה. היא חוזרת לעבודה מחר ב-9:00 ותטפל בה."
    assert await bot_texts(db) == [expected]


HANDOFF_WORDING = "העברתי את הפנייה למזכירה. היא חוזרת לעבודה מחר ב-9:00 ותחזור אלייך."


async def test_the_model_may_say_the_return_time_it_was_given(db, llm, fake, customer, week):
    await mock_clock(db, wall(3, 20))
    fake.on(Analysis, analysis(Intent.ORDER_STATUS))
    fake.on(Answer, answer(HANDOFF_WORDING, []))
    await send(customer, "מה עם ההזמנה שלי?")
    await run(llm)
    assert await bot_texts(db) == [HANDOFF_WORDING]
    assert "מחר ב-9:00" in fake.calls[-1].system


async def test_the_model_may_not_invent_a_return_time(db, llm, fake, customer):
    # No work hours: the return time is unknown, so "tomorrow" is blocked.
    fake.on(Analysis, analysis(Intent.ORDER_STATUS))
    fake.on(Answer, answer(HANDOFF_WORDING, []))
    await send(customer, "מה עם ההזמנה שלי?")
    await run(llm)
    assert await bot_texts(db) == [await template(db, TemplateKey.ESCALATION)]
    assert "unknown" in fake.calls[-1].system


# --- Alerts and the daily summary ---


async def test_staff_alerts_wait_for_the_end_of_a_closure(db, mail):
    today = (await now_of(db)).astimezone(ISRAEL).date()
    db.add(ScheduleException(date_from=today, date_to=today, mode=ScheduleExceptionMode.CLOSED))
    db.add(Notification(kind=NotificationKind.URGENT_INQUIRY))
    await queue_failure_alert(db, Failure.SEND)
    await db.commit()
    await deliver(mail)
    # The failure reaches the administrator; the urgent alert waits.
    assert [to for to, _, _ in mail.sent] == ["admin@example.com"]
    urgent = next(n for n in await notifications(db) if n.kind == NotificationKind.URGENT_INQUIRY)
    assert urgent.status == NotificationStatus.QUEUED
    assert urgent.attempts == 0
    assert urgent.next_attempt_at > await now_of(db)


async def test_the_daily_summary_is_sent_on_working_days_only(db, week):
    # 2026-12-25 is a Friday, the 27th a Sunday.
    assert not await schedule_daily_summary(db, israel(9, day=25))
    assert not await schedule_daily_summary(db, israel(9, day=26))
    holiday = date(2026, 12, 28)
    db.add(ScheduleException(date_from=holiday, date_to=holiday, mode=ScheduleExceptionMode.CLOSED))
    vacation = date(2026, 12, 29)
    db.add(
        ScheduleException(
            date_from=vacation, date_to=vacation, mode=ScheduleExceptionMode.SECRETARY_OFF
        )
    )
    await db.commit()
    assert not await schedule_daily_summary(db, israel(9, day=28))
    assert not await schedule_daily_summary(db, israel(9, day=29))
    assert await schedule_daily_summary(db, israel(9, day=27))
    assert [n.key for n in await notifications(db)] == ["2026-12-27"]


async def test_a_partial_day_off_is_still_a_working_day(db, week):
    day = date(2026, 12, 27)
    db.add(
        ScheduleException(
            date_from=day,
            date_to=day,
            time_from=time(9),
            time_to=time(12),
            mode=ScheduleExceptionMode.SECRETARY_OFF,
        )
    )
    await db.commit()
    assert await schedule_daily_summary(db, israel(9, day=27))


# --- Human handling ends after a quiet week ---


async def test_human_handling_ends_after_a_quiet_week(db, customer):
    await send(customer, "שלום")
    conversation = await conversation_of(db)
    await set_human_handling(db, conversation, True)
    assert await release_idle_handling(db) == 0

    days = get_settings().pipeline.inactive_days + 1
    await db.execute(update(Message).values(created_at=func.now() - timedelta(days=days)))
    await db.execute(update(Conversation).values(created_at=func.now() - timedelta(days=days)))
    await db.commit()
    assert await release_idle_handling(db) == 1
    conversation = await conversation_of(db)
    assert (conversation.human_handling, conversation.awaiting_human) == (False, False)
