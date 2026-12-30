"""The test chat: talk to the bot as a customer, and act as the secretary.

Registered only when ENVIRONMENT is not prod (see app.main), so these routes and the model
output they show do not exist in production at all.
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_owner
from app.bot_hours import ISRAEL, MOCK_OFFSET, bot_status, hours_clock
from app.bot_settings import put_bot_setting
from app.channels.test_chat import CHANNEL
from app.db.session import get_db
from app.errors import ApiError
from app.inbox import (
    active_conversation,
    close_conversation,
    receive_customer_message,
    record_secretary_message,
    set_human_handling,
)
from app.models import Conversation, Customer, Inquiry, Message, User
from app.models.enums import ConversationStatus, ProcessingStatus, SenderRole

router = APIRouter(prefix="/test-chat", tags=["test-chat"])

MAX_TEXT = 4096

# Customer messages the bot has not answered yet.
WAITING = {ProcessingStatus.PENDING, ProcessingStatus.PROCESSING}


class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class CustomerOut(BaseModel):
    id: int
    name: str | None
    # The approved name, given by the customer herself.
    display_name: str | None = None


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    # Sending the same id twice simulates a channel delivering a message twice.
    client_message_id: str | None = Field(default=None, max_length=64, pattern=r"^[\w-]+$")


class MessageOut(BaseModel):
    id: int
    direction: str
    sender_role: str
    text: str | None
    processing_status: str | None
    delivery_status: str | None
    created_at: datetime
    metadata: dict[str, Any]


class InquiryOut(BaseModel):
    """The inquiry as the secretary will see it."""

    id: int
    type: str
    status: str
    priority: str
    handoff_reason: str | None
    summary: str | None
    details: dict[str, Any]
    missing_fields: list[str]
    is_complete: bool
    partial_reason: str | None
    updated_after_creation: bool
    contact_for: str | None
    created_at: datetime


class ConversationOut(BaseModel):
    id: int
    status: str
    human_handling: bool
    awaiting_human: bool
    current_flow: str | None
    step: str | None
    collected_data: dict[str, Any]
    missing_fields: list[str]


class ChatOut(BaseModel):
    customer: CustomerOut
    conversation: ConversationOut | None
    messages: list[MessageOut]
    # A customer message is waiting for the bot while the bot is active.
    bot_typing: bool
    inquiries: list[InquiryOut]


def _customer_out(customer: Customer) -> CustomerOut:
    return CustomerOut(
        id=customer.id, name=customer.profile_name, display_name=customer.display_name
    )


async def _customer(db: AsyncSession, customer_id: int) -> Customer:
    customer = await db.get(Customer, customer_id)
    if customer is None or customer.external_channel != CHANNEL or customer.deleted_at:
        raise ApiError(404, "not_found", "No such test customer")
    return customer


async def _latest_conversation(db: AsyncSession, customer: Customer) -> Conversation | None:
    return await db.scalar(
        select(Conversation)
        .where(Conversation.customer_id == customer.id, Conversation.deleted_at.is_(None))
        .order_by(Conversation.id.desc())
        .limit(1)
    )


@router.get("/customers")
async def list_customers(
    _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> list[CustomerOut]:
    customers = await db.scalars(
        select(Customer)
        .where(Customer.external_channel == CHANNEL, Customer.deleted_at.is_(None))
        .order_by(Customer.id.desc())
    )
    return [_customer_out(customer) for customer in customers]


@router.post("/customers", status_code=201)
async def create_customer(
    body: CustomerIn, _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> CustomerOut:
    customer = Customer(
        external_channel=CHANNEL, external_id=uuid.uuid4().hex, profile_name=body.name.strip()
    )
    db.add(customer)
    await db.commit()
    return _customer_out(customer)


@router.get("/customers/{customer_id}")
async def get_chat(
    customer_id: int, _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> ChatOut:
    customer = await _customer(db, customer_id)
    conversation = await _latest_conversation(db, customer)
    if conversation is None:
        return ChatOut(
            customer=_customer_out(customer),
            conversation=None,
            messages=[],
            bot_typing=False,
            inquiries=[],
        )
    messages = list(
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at, Message.id)
        )
    )
    waiting = any(
        m.sender_role == SenderRole.CUSTOMER and m.processing_status in WAITING for m in messages
    )
    bot_typing = waiting and (await bot_status(db, await db.scalar(select(func.now())))).active
    inquiries = await db.scalars(
        select(Inquiry).where(Inquiry.conversation_id == conversation.id).order_by(Inquiry.id)
    )
    return ChatOut(
        customer=_customer_out(customer),
        conversation=ConversationOut(
            id=conversation.id,
            status=conversation.status,
            human_handling=conversation.human_handling,
            awaiting_human=conversation.awaiting_human,
            current_flow=conversation.current_flow,
            step=conversation.step,
            collected_data=conversation.collected_data,
            missing_fields=conversation.missing_fields,
        ),
        messages=[
            MessageOut(
                id=m.id,
                direction=m.direction,
                sender_role=m.sender_role,
                text=m.text,
                processing_status=m.processing_status,
                delivery_status=m.delivery_status,
                created_at=m.created_at,
                metadata=m.extra,
            )
            for m in messages
        ],
        bot_typing=bot_typing,
        inquiries=[
            InquiryOut(
                id=i.id,
                type=i.type,
                status=i.status,
                priority=i.priority,
                handoff_reason=i.handoff_reason,
                summary=i.bot_summary or i.summary,
                details=i.details,
                missing_fields=i.missing_fields,
                is_complete=i.is_complete,
                partial_reason=i.partial_reason,
                updated_after_creation=i.updated_after_creation,
                contact_for=i.contact_for,
                created_at=i.created_at,
            )
            for i in inquiries
        ],
    )


@router.post("/customers/{customer_id}/messages", status_code=202)
async def send_as_customer(
    customer_id: int,
    body: TextIn,
    _: User = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    customer = await _customer(db, customer_id)
    external_id = f"{CHANNEL}:in:{body.client_message_id or uuid.uuid4().hex}"
    message = await receive_customer_message(db, customer, external_id, body.text)
    return {"duplicate": message is None}


@router.post("/customers/{customer_id}/secretary-messages", status_code=204)
async def send_as_secretary(
    customer_id: int,
    body: TextIn,
    user: User = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
) -> None:
    customer = await _customer(db, customer_id)
    conversation = await active_conversation(db, customer)
    await record_secretary_message(db, conversation, body.text, user.id)


async def _active_or_404(db: AsyncSession, customer: Customer) -> Conversation:
    conversation = await _latest_conversation(db, customer)
    if conversation is None or conversation.status != ConversationStatus.ACTIVE:
        raise ApiError(404, "not_found", "No open conversation")
    return conversation


@router.post("/customers/{customer_id}/handling", status_code=204)
async def take_over(
    customer_id: int, _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> None:
    """ "I'm handling it"."""
    conversation = await _active_or_404(db, await _customer(db, customer_id))
    await set_human_handling(db, conversation, True)


@router.post("/customers/{customer_id}/return-to-bot", status_code=204)
async def return_to_bot(
    customer_id: int, _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> None:
    conversation = await _active_or_404(db, await _customer(db, customer_id))
    await set_human_handling(db, conversation, False)


@router.post("/customers/{customer_id}/reset", status_code=204)
async def reset(
    customer_id: int, _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> None:
    """Close the conversation, so the next message starts a new one."""
    conversation = await _active_or_404(db, await _customer(db, customer_id))
    await close_conversation(db, conversation)


class ClockIn(BaseModel):
    # Israel time when no offset is given. None: back to the real clock.
    now: datetime | None


class ClockOut(BaseModel):
    now: datetime
    mocked: bool
    bot_mode: str
    reason: str


async def _clock(db: AsyncSession) -> ClockOut:
    real = await db.scalar(select(func.now()))
    now = await hours_clock(db, real)
    status = await bot_status(db, real)
    return ClockOut(
        now=now.astimezone(ISRAEL), mocked=now != real, bot_mode=status.mode, reason=status.reason
    )


@router.get("/clock")
async def get_clock(
    _: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> ClockOut:
    return await _clock(db)


@router.put("/clock")
async def set_clock(
    body: ClockIn, user: User = Depends(require_owner), db: AsyncSession = Depends(get_db)
) -> ClockOut:
    """Mock time for testing bot hours. It moves on from the time set, like a real clock, and
    changes only what the hours rules see."""
    offset = None
    if body.now is not None:
        target = body.now if body.now.tzinfo else body.now.replace(tzinfo=ISRAEL)
        offset = (target - await db.scalar(select(func.now()))).total_seconds()
    await put_bot_setting(db, MOCK_OFFSET, offset, user.id)
    await db.commit()
    return await _clock(db)
