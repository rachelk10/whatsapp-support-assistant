"""Sending outgoing messages that the pipeline wrote as queued, with retries and backoff."""

import logging
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.bot_hours import is_bot_active
from app.channels import get_adapter
from app.config import get_settings
from app.models import Conversation, Customer, Message
from app.models.enums import DeliveryStatus, MessageDirection

logger = logging.getLogger(__name__)

# How long a message waits when the bot is not active at sending time.
INACTIVE_DELAY = timedelta(minutes=1)


async def send_next(db: AsyncSession) -> bool:
    """Send one due message. Returns whether one was found."""
    earlier = aliased(Message)
    waiting_behind = (
        select(earlier.id)
        .where(
            earlier.conversation_id == Message.conversation_id,
            earlier.delivery_status == DeliveryStatus.QUEUED,
            earlier.id < Message.id,
        )
        .exists()
    )
    message = await db.scalar(
        select(Message)
        .where(
            Message.direction == MessageDirection.OUTBOUND,
            Message.delivery_status == DeliveryStatus.QUEUED,
            or_(Message.next_attempt_at.is_(None), Message.next_attempt_at <= func.now()),
            # Messages of one conversation leave in the order they were written.
            ~waiting_behind,
        )
        .order_by(Message.id)
        .limit(1)
        .with_for_update(skip_locked=True, of=Message)
    )
    if message is None:
        await db.rollback()
        return False

    now = await db.scalar(select(func.now()))
    if not await is_bot_active(db, now):
        message.next_attempt_at = now + INACTIVE_DELAY
        await db.commit()
        return True

    customer = await db.scalar(
        select(Customer)
        .join(Conversation, and_(Conversation.customer_id == Customer.id))
        .where(Conversation.id == message.conversation_id)
    )
    assert customer is not None
    try:
        external_id = await get_adapter(customer.external_channel).send(customer, message)
    except Exception as exc:
        _schedule_retry(message, now, type(exc).__name__)
    else:
        message.delivery_status = DeliveryStatus.SENT
        message.external_message_id = external_id
    await db.commit()
    return True


def _schedule_retry(message: Message, now, error: str) -> None:
    backoff = get_settings().outbox.backoff_seconds
    message.attempts += 1
    if message.attempts > len(backoff):
        message.delivery_status = DeliveryStatus.FAILED
        message.extra = {**message.extra, "send_error": error}
        # The secretary sees it as "not sent"; the email alert is added in stage 4.
        logger.error(
            "outgoing message failed",
            extra={"fields": {"message_id": message.id, "error": error}},
        )
        return
    message.next_attempt_at = now + timedelta(seconds=backoff[message.attempts - 1])
    logger.warning(
        "sending failed; will retry",
        extra={"fields": {"message_id": message.id, "error": error, "attempt": message.attempts}},
    )
