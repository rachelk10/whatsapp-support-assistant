from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.channels.test_chat import TestChatAdapter
from app.config import get_settings
from app.models import Conversation, Customer, Message
from app.models.enums import DeliveryStatus, MessageDirection, MessageType, SenderRole
from app.outbox import send_next


@pytest.fixture
async def conversation(db) -> Conversation:
    customer = Customer(external_channel="test_chat", external_id="c1")
    db.add(customer)
    await db.flush()
    conversation = Conversation(customer_id=customer.id)
    db.add(conversation)
    await db.commit()
    return conversation


async def queue(db, conversation, text: str, **values) -> Message:
    message = Message(
        conversation_id=conversation.id,
        direction=MessageDirection.OUTBOUND,
        sender_role=SenderRole.BOT,
        type=MessageType.TEXT,
        text=text,
        delivery_status=DeliveryStatus.QUEUED,
        **values,
    )
    db.add(message)
    await db.commit()
    return message


async def statuses(db) -> list[tuple[str, DeliveryStatus, int]]:
    db.expire_all()
    rows = await db.execute(
        select(Message.text, Message.delivery_status, Message.attempts).order_by(Message.id)
    )
    return [tuple(row) for row in rows]


async def test_queued_messages_are_sent_in_order(db, conversation):
    await queue(db, conversation, "a")
    await queue(db, conversation, "b")
    assert await send_next(db)
    assert await send_next(db)
    assert not await send_next(db)
    assert await statuses(db) == [("a", DeliveryStatus.SENT, 0), ("b", DeliveryStatus.SENT, 0)]
    db.expire_all()
    ids = list(await db.scalars(select(Message.external_message_id).order_by(Message.id)))
    assert all(i.startswith("test_chat:out:") for i in ids)


async def test_a_later_message_waits_for_an_earlier_one(db, conversation):
    await queue(db, conversation, "a", next_attempt_at=func.now() + timedelta(minutes=5))
    await queue(db, conversation, "b")
    assert not await send_next(db)
    assert [status for _, status, _ in await statuses(db)] == [DeliveryStatus.QUEUED] * 2


async def test_failed_sends_back_off_then_fail(db, conversation, monkeypatch):
    async def broken(self, customer, message):
        raise ConnectionError("down")

    monkeypatch.setattr(TestChatAdapter, "send", broken)
    message_id = (await queue(db, conversation, "a")).id
    backoff = get_settings().outbox.backoff_seconds
    for attempt in range(1, len(backoff) + 2):
        assert await send_next(db)
        db.expire_all()
        current = await db.get(Message, message_id)
        if attempt <= len(backoff):
            assert (current.delivery_status, current.attempts) == (DeliveryStatus.QUEUED, attempt)
            assert not await send_next(db)  # not due yet
            current.next_attempt_at = func.now()
            await db.commit()
    assert current.delivery_status == DeliveryStatus.FAILED
    assert current.extra["send_error"] == "ConnectionError"
