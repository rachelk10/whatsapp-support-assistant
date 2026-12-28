"""Saving messages that arrive from any channel, and the secretary's control of a conversation.

Channel adapters call these functions. Nothing here knows which channel is in use.
"""

from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot_hours import bot_status, current_period
from app.config import get_settings
from app.models import Conversation, Customer, Message
from app.models.enums import (
    ConversationStatus,
    DeliveryStatus,
    MessageDirection,
    MessageType,
    ProcessingStatus,
    SenderRole,
)

# Message metadata key: the bot's mode (app.bot_hours.BotMode) when the message arrived.
RECEIVED_MODE = "received_mode"
# Message metadata key: the secretary pressed "I'm handling it" after this message arrived.
SEEN_BY_SECRETARY = "seen_by_secretary"


async def active_conversation(db: AsyncSession, customer: Customer) -> Conversation:
    """The customer's open conversation, or a new one after a long silence."""
    inactive = timedelta(days=get_settings().pipeline.inactive_days)
    conversation = await _find_active(db, customer.id)
    if conversation is not None:
        last = conversation.last_customer_message_at or conversation.created_at
        if last >= await db.scalar(select(func.now() - inactive)):
            return conversation
        conversation.status = ConversationStatus.CLOSED
        await db.flush()
    try:
        async with db.begin_nested():
            conversation = Conversation(customer_id=customer.id)
            db.add(conversation)
    except IntegrityError:
        # Another request opened it at the same moment.
        conversation = await _find_active(db, customer.id)
        assert conversation is not None
    return conversation


async def _find_active(db: AsyncSession, customer_id: int) -> Conversation | None:
    return await db.scalar(
        select(Conversation)
        .where(
            Conversation.customer_id == customer_id,
            Conversation.status == ConversationStatus.ACTIVE,
            Conversation.deleted_at.is_(None),
        )
        .with_for_update(key_share=True)
    )


async def receive_customer_message(
    db: AsyncSession,
    customer: Customer,
    external_message_id: str,
    text: str | None,
    message_type: MessageType = MessageType.TEXT,
) -> Message | None:
    """Save before anything else. A message already saved returns None and is not processed."""
    conversation = await active_conversation(db, customer)
    # Whether the bot was active when it arrived. A message that waited while the secretary
    # was available or on a closed day gets after_hours_check first (app.pipeline.processor).
    status = await bot_status(db, await db.scalar(select(func.now())))
    message_id = await db.scalar(
        insert(Message)
        .values(
            conversation_id=conversation.id,
            direction=MessageDirection.INBOUND,
            sender_role=SenderRole.CUSTOMER,
            type=message_type,
            text=text,
            external_message_id=external_message_id,
            processing_status=ProcessingStatus.PENDING,
            extra={RECEIVED_MODE: status.mode.value},
        )
        .on_conflict_do_nothing(index_elements=[Message.external_message_id])
        .returning(Message.id)
    )
    if message_id is None:
        await db.rollback()
        return None
    conversation.last_customer_message_at = func.now()
    await db.commit()
    return await db.get(Message, message_id)


async def record_secretary_message(
    db: AsyncSession,
    conversation: Conversation,
    text: str,
    user_id: int | None = None,
    external_message_id: str | None = None,
) -> Message:
    """A message the secretary already sent. The bot leaves the conversation."""
    message = Message(
        conversation_id=conversation.id,
        direction=MessageDirection.OUTBOUND,
        sender_role=SenderRole.SECRETARY,
        type=MessageType.TEXT,
        text=text,
        external_message_id=external_message_id,
        delivery_status=DeliveryStatus.SENT,
        sent_by_user_id=user_id,
    )
    db.add(message)
    conversation.human_handling = True
    conversation.awaiting_human = False
    # She took over: the bot stops answering here.
    conversation.pending_handoff_inquiry_id = None
    conversation.version += 1
    await db.commit()
    return message


async def set_human_handling(db: AsyncSession, conversation: Conversation, on: bool) -> None:
    """ "I'm handling it" and "return to bot"."""
    conversation.human_handling = on
    conversation.pending_handoff_inquiry_id = None
    if on:
        # Like a reply from her: what the customer wrote before the press does not get
        # handled_ack ("she will get back to you") while the secretary is handling it.
        unprocessed = await db.scalars(
            select(Message).where(
                Message.conversation_id == conversation.id,
                Message.sender_role == SenderRole.CUSTOMER,
                Message.processing_status.in_(
                    (ProcessingStatus.PENDING, ProcessingStatus.PROCESSING)
                ),
            )
        )
        for message in unprocessed:
            message.extra = {**message.extra, SEEN_BY_SECRETARY: True}
        # Nor what she writes after it in this bot period: the secretary is on it. The
        # period is recorded first, so that the press falls inside it.
        now = await db.scalar(select(func.now()))
        await current_period(db, now)
        conversation.last_handoff_ack_at = now
    else:
        conversation.awaiting_human = False
    conversation.version += 1
    await db.commit()


async def release_idle_handling(db: AsyncSession) -> int:
    """Human handling ends after inactive_days without a message in the conversation. Runs
    in the timer scan."""
    days = timedelta(days=get_settings().pipeline.inactive_days)
    recent = (
        select(Message.id)
        .where(
            Message.conversation_id == Conversation.id,
            Message.created_at > func.now() - days,
        )
        .exists()
    )
    result = await db.execute(
        update(Conversation)
        .where(
            Conversation.human_handling.is_(True),
            Conversation.created_at < func.now() - days,
            ~recent,
        )
        .values(
            human_handling=False,
            awaiting_human=False,
            pending_handoff_inquiry_id=None,
            version=Conversation.version + 1,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return result.rowcount


async def close_conversation(db: AsyncSession, conversation: Conversation) -> None:
    """The next customer message opens a new conversation. Its pending messages are skipped."""
    await db.execute(
        update(Message)
        .where(
            Message.conversation_id == conversation.id,
            Message.processing_status == ProcessingStatus.PENDING,
        )
        .values(processing_status=ProcessingStatus.SKIPPED, extra={"skip_reason": "closed"})
    )
    conversation.status = ConversationStatus.CLOSED
    await db.commit()
