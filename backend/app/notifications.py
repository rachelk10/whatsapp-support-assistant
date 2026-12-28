"""Email alerts to staff: urgent inquiries, failures and the daily summary.

Like the Outbox, an alert is first a row in notifications, written in the transaction that
caused it, and the Worker sends it with retries. So an alert is not lost when the email
server is down, and the transaction that created an urgent inquiry cannot send an email
for an inquiry that was rolled back.
"""

import logging
import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.bot_hours import BotMode, bot_status, is_working_day
from app.bot_settings import bot_setting
from app.config import get_settings
from app.inbox import RECEIVED_MODE
from app.mailer import EmailSender
from app.models import BotSetting, Conversation, Customer, Inquiry, Message, Notification
from app.models.enums import (
    ConversationStatus,
    InquiryPriority,
    InquiryStatus,
    NotificationKind,
    NotificationStatus,
    ProcessingStatus,
    SenderRole,
)
from app.pipeline.inquiries import OPEN_STATUSES, labels

logger = logging.getLogger(__name__)

ISRAEL = ZoneInfo("Asia/Jerusalem")
LAST_SUMMARY_DATE = "last_summary_date"
SUMMARY_TIME = "daily_summary_time"
ALERT_EMAIL = "alert_email"
ADMIN_EMAIL = "admin_email"
# How often an alert held back by a closure is looked at again.
CLOSURE_RECHECK = timedelta(minutes=1)


class Failure:
    """Kinds of failure emailed to the administrator. Their wording is in emails.toml."""

    PROCESSING = "processing_failed"
    SEND = "send_failed"
    LLM_UNAVAILABLE = "llm_unavailable"
    LLM_BUDGET = "llm_budget"


@dataclass(frozen=True)
class Email:
    subject: str
    body: str


@lru_cache
def _wording(path: Path) -> dict[str, Any]:
    with path.open("rb") as file:
        return tomllib.load(file)


def wording() -> dict[str, Any]:
    return _wording(get_settings().alerts.emails_file)


# --- Queueing. Each is part of the caller's transaction. ---


def queue_urgent_alert(db: AsyncSession, inquiry: Inquiry) -> None:
    db.add(Notification(kind=NotificationKind.URGENT_INQUIRY, inquiry_id=inquiry.id))


async def queue_failure_alert(db: AsyncSession, failure: str) -> None:
    """At most one email for the same failure in failure_alert_minutes."""
    minutes = get_settings().alerts.failure_alert_minutes
    recent = await db.scalar(
        select(
            exists().where(
                Notification.kind == NotificationKind.FAILURE,
                Notification.key == failure,
                Notification.created_at > func.now() - timedelta(minutes=minutes),
            )
        )
    )
    if not recent:
        db.add(Notification(kind=NotificationKind.FAILURE, key=failure))


async def schedule_daily_summary(db: AsyncSession, now: datetime | None = None) -> bool:
    """Once a day, from the summary time on. last_summary_date and the summary row are
    written together, so a restart does not send it twice. Runs in the timer scan.

    now: the database clock when not given (tests give it).
    """
    if now is None:
        now = await db.scalar(select(func.now()))
    local = now.astimezone(ISRAEL)
    default = get_settings().alerts.daily_summary_time
    at = time.fromisoformat(await bot_setting(db, SUMMARY_TIME, default))
    today = local.date().isoformat()
    if local.time() < at or not await is_working_day(db, local.date()):
        # On a day off it waits for the next working day, and covers both.
        await db.rollback()
        return False
    last = await db.scalar(
        select(BotSetting).where(BotSetting.key == LAST_SUMMARY_DATE).with_for_update()
    )
    if last is not None and last.value == today:
        await db.rollback()
        return False
    statement = insert(BotSetting).values(key=LAST_SUMMARY_DATE, value=today)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[BotSetting.key], set_={"value": statement.excluded.value}
        )
    )
    await db.execute(
        insert(Notification)
        .values(kind=NotificationKind.DAILY_SUMMARY, key=today)
        .on_conflict_do_nothing(
            index_elements=[Notification.key],
            index_where=Notification.kind == NotificationKind.DAILY_SUMMARY,
        )
    )
    await db.commit()
    return True


# --- Sending. Runs in the Worker. ---


async def send_next_notification(db: AsyncSession, sender: EmailSender) -> bool:
    """Send one due email. Returns whether one was found."""
    notification = await db.scalar(
        select(Notification)
        .where(
            Notification.status == NotificationStatus.QUEUED,
            or_(
                Notification.next_attempt_at.is_(None),
                Notification.next_attempt_at <= func.now(),
            ),
        )
        .order_by(Notification.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if notification is None:
        await db.rollback()
        return False
    fields = {"notification_id": notification.id, "kind": notification.kind.value}

    now = await db.scalar(select(func.now()))
    if notification.kind != NotificationKind.FAILURE:
        # Staff are not emailed on Shabbat or a holiday: the alert waits for its end.
        # Failures still reach the administrator at once.
        if (await bot_status(db, now)).mode == BotMode.CLOSED:
            notification.next_attempt_at = now + CLOSURE_RECHECK
            await db.commit()
            return True

    recipient = await _recipient(db, notification.kind)
    if not recipient:
        notification.status = NotificationStatus.FAILED
        notification.error = "no_recipient"
        logger.error("no recipient for an email alert", extra={"fields": fields})
        await db.commit()
        return True

    email = await build_email(db, notification)
    try:
        await sender.send(recipient, email.subject, email.body)
    except Exception as exc:
        _retry_later(notification, now, type(exc).__name__)
    else:
        notification.status = NotificationStatus.SENT
        notification.sent_at = func.now()
        logger.info("email alert sent", extra={"fields": fields})
    await db.commit()
    return True


async def _recipient(db: AsyncSession, kind: NotificationKind) -> str:
    alerts = get_settings().alerts
    if kind == NotificationKind.FAILURE:
        return await bot_setting(db, ADMIN_EMAIL, alerts.admin_email)
    return await bot_setting(db, ALERT_EMAIL, alerts.alert_email)


def _retry_later(notification: Notification, now: datetime, error: str) -> None:
    backoff = get_settings().alerts.backoff_seconds
    notification.attempts += 1
    notification.error = error
    fields = {"notification_id": notification.id, "error": error}
    if notification.attempts > len(backoff):
        notification.status = NotificationStatus.FAILED
        logger.error("email alert failed", extra={"fields": fields})
        return
    notification.next_attempt_at = now + timedelta(seconds=backoff[notification.attempts - 1])
    logger.warning("email alert failed; will retry", extra={"fields": fields})


# --- Content. Built at sending time: names, types and links only. ---


async def build_email(db: AsyncSession, notification: Notification) -> Email:
    match notification.kind:
        case NotificationKind.URGENT_INQUIRY:
            assert notification.inquiry_id is not None
            return await _urgent_email(db, notification.inquiry_id)
        case NotificationKind.FAILURE:
            return _failure_email(notification.key or "")
        case NotificationKind.DAILY_SUMMARY:
            return await _summary_email(db, date.fromisoformat(notification.key or ""))


def _fill(text: str, **values: Any) -> str:
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def _link(path: str) -> str:
    return get_settings().public_url.rstrip("/") + path


def _customer_name(customer: Customer | None, words: dict[str, Any]) -> str:
    name = customer and (customer.display_name or customer.profile_name)
    return " ".join(name.split()) if name else words["summary"]["no_name"]


async def _urgent_email(db: AsyncSession, inquiry_id: int) -> Email:
    words = wording()
    names = labels()
    inquiry = await db.get(Inquiry, inquiry_id)
    assert inquiry is not None
    customer = await db.get(Customer, inquiry.customer_id)
    type_text = names["types"].get(inquiry.type.value, inquiry.type.value)
    reason = inquiry.handoff_reason
    reason_text = names["reasons"].get(reason.value, reason.value) if reason else None
    values = {
        "type": type_text,
        # The reason only when it adds something: for a complaint it is the type again.
        "reason_line": (
            _fill(words["urgent"]["reason_line"], reason=reason_text)
            if reason_text and reason_text != type_text
            else ""
        ),
        "customer": _customer_name(customer, words),
        # What the bot recorded, built from the structured fields. The first summary line
        # repeats the type and the name, which the email already gives.
        "details": "\n".join((inquiry.summary or "").splitlines()[1:]),
        "link": _link(f"/inquiries/{inquiry.id}"),
    }
    body = _fill(words["urgent"]["body"], **values)
    return Email(
        _fill(words["urgent"]["subject"], **values), re.sub(r"\n{3,}", "\n\n", body).strip()
    )


def _failure_email(failure: str) -> Email:
    words = wording()
    values = {
        "failure": words["failures"].get(failure, failure),
        "minutes": get_settings().alerts.failure_alert_minutes,
        "link": _link("/health"),
    }
    return Email(
        _fill(words["failure"]["subject"], **values), _fill(words["failure"]["body"], **values)
    )


async def _summary_email(db: AsyncSession, day: date) -> Email:
    words = wording()
    text = words["summary"]
    names = labels()["types"]
    sections: list[str] = []

    open_inquiries = list(
        await db.execute(
            select(Inquiry, Customer)
            .join(Customer, Customer.id == Inquiry.customer_id)
            .where(Inquiry.deleted_at.is_(None), Inquiry.status.in_(OPEN_STATUSES))
            .order_by(
                (Inquiry.priority == InquiryPriority.URGENT).desc(),
                Inquiry.created_at,
                Inquiry.id,
            )
        )
    )

    def line(inquiry: Inquiry, customer: Customer) -> str:
        mark = f"[{text['urgent']}] " if inquiry.priority == InquiryPriority.URGENT else ""
        kind = names.get(inquiry.type.value, inquiry.type.value)
        name = _customer_name(customer, words)
        return f"- {mark}{kind} · {name} · {_link(f'/inquiries/{inquiry.id}')}"

    new = [line(i, c) for i, c in open_inquiries if i.status == InquiryStatus.NEW and i.is_complete]
    partial = [line(i, c) for i, c in open_inquiries if not i.is_complete]
    waiting = [
        f"- {_customer_name(w.customer, words)} · {text['waiting_since']} "
        f"{w.since.astimezone(ISRAEL):%d.%m %H:%M} · {_link(f'/conversations/{w.conversation_id}')}"
        for w in await waiting_conversations(db)
    ]
    for title, items in (
        (text["new_inquiries"], new),
        (text["partial_inquiries"], partial),
        (text["waiting"], waiting),
    ):
        if items:
            sections.append(f"{title} ({len(items)}):\n" + "\n".join(items))
    body = "\n\n".join(sections) if sections else text["empty"]
    return Email(_fill(text["subject"], date=f"{day:%d.%m.%Y}"), body)


@dataclass(frozen=True)
class Waiting:
    conversation_id: int
    customer: Customer
    # Her first message that has not been answered.
    since: datetime
    human_handling: bool


async def waiting_conversations(db: AsyncSession) -> list[Waiting]:
    """Conversations in which the customer wrote and nobody answered yet, the longest wait
    first. Counted after the secretary's last message: in human handling, every customer
    message; otherwise the messages the bot did not answer (they came while the secretary
    was available, wait for her reply to after_hours_check, were too old, or failed)."""
    secretary = aliased(Message)
    last_secretary = (
        select(func.max(secretary.created_at))
        .where(
            secretary.conversation_id == Conversation.id,
            secretary.sender_role == SenderRole.SECRETARY,
        )
        .correlate(Conversation)
        .scalar_subquery()
    )
    received = Message.extra[RECEIVED_MODE].astext
    not_for_the_bot = or_(
        Message.processing_status.in_([ProcessingStatus.SKIPPED, ProcessingStatus.FAILED]),
        and_(
            Message.processing_status == ProcessingStatus.PENDING,
            received.is_distinct_from(BotMode.ACTIVE.value),
        ),
    )
    since = (
        select(func.min(Message.created_at))
        .where(
            Message.conversation_id == Conversation.id,
            Message.sender_role == SenderRole.CUSTOMER,
            or_(last_secretary.is_(None), Message.created_at > last_secretary),
            or_(Conversation.human_handling.is_(True), not_for_the_bot),
        )
        .correlate(Conversation)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(Conversation.id, Customer, since.label("since"), Conversation.human_handling)
        .join(Customer, Customer.id == Conversation.customer_id)
        .where(
            Conversation.status == ConversationStatus.ACTIVE,
            Conversation.deleted_at.is_(None),
            Customer.is_blocked.is_(False),
            since.is_not(None),
        )
        .order_by(since)
    )
    return [Waiting(row[0], row[1], row[2], row[3]) for row in rows]
