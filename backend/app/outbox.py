"""Sending outgoing messages that the pipeline wrote as queued, with retries and backoff.

Before a bot message leaves, the conversation is checked again: if the secretary wrote after
it was written, or took the conversation over, it is cancelled. A handoff message (marked
"handoff"), and the bot's answers between its handoff and the secretary's takeover, are
meant for a conversation in human handling, and are cancelled only by a secretary message.
"""

import logging
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.bot_hours import is_bot_active
from app.channels import get_adapter
from app.config import get_settings
from app.models import Conversation, Customer, Message
from app.models.enums import DeliveryStatus, MessageDirection, SenderRole
from app.notifications import Failure, queue_failure_alert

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

    reason = await _cancel_reason(db, message)
    if reason is not None:
        message.delivery_status = DeliveryStatus.CANCELLED
        message.extra = {**message.extra, "cancel_reason": reason}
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
        if _schedule_retry(message, now, type(exc).__name__):
            await queue_failure_alert(db, Failure.SEND)
    else:
        message.delivery_status = DeliveryStatus.SENT
        message.external_message_id = external_id
    await db.commit()
    return True


async def _cancel_reason(db: AsyncSession, message: Message) -> str | None:
    if message.sender_role != SenderRole.BOT:
        return None
    secretary_wrote = await db.scalar(
        select(Message.id)
        .where(
            Message.conversation_id == message.conversation_id,
            Message.sender_role == SenderRole.SECRETARY,
            Message.id > message.id,
        )
        .limit(1)
    )
    if secretary_wrote is not None:
        return "secretary_wrote"
    row = (
        await db.execute(
            select(Conversation.human_handling, Conversation.pending_handoff_inquiry_id).where(
                Conversation.id == message.conversation_id
            )
        )
    ).one()
    taken_over = row.human_handling and row.pending_handoff_inquiry_id is None
    if taken_over and not message.extra.get("handoff"):
        return "secretary_took_over"
    return None


def _schedule_retry(message: Message, now, error: str) -> bool:
    """Returns True when the attempts are exhausted and the message failed."""
    backoff = get_settings().outbox.backoff_seconds
    message.attempts += 1
    if message.attempts > len(backoff):
        message.delivery_status = DeliveryStatus.FAILED
        message.extra = {**message.extra, "send_error": error}
        # The secretary sees it as "not sent", and the administrator gets an email.
        logger.error(
            "outgoing message failed",
            extra={"fields": {"message_id": message.id, "error": error}},
        )
        return True
    message.next_attempt_at = now + timedelta(seconds=backoff[message.attempts - 1])
    logger.warning(
        "sending failed; will retry",
        extra={"fields": {"message_id": message.id, "error": error, "attempt": message.attempts}},
    )
    return False
