"""The demo screen: the business owner writes to the bot as a customer and sees what the
secretary would receive, without the debugging details of the test chat.

Registered only when ENVIRONMENT is not prod (see app.main), like the test chat. Each demo
user has her own test customers: one per "new conversation", so every conversation starts
fresh (no approved name, no earlier inquiries). They are ordinary test-chat customers, so the
developer can open them in the test chat and see what the bot decided.
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_demo
from app.bot_hours import bot_status
from app.channels.test_chat import CHANNEL
from app.db.session import get_db
from app.errors import ApiError
from app.inbox import receive_customer_message
from app.models import Conversation, Customer, Inquiry, Message, User
from app.models.enums import (
    DeliveryStatus,
    InquiryPriority,
    InquiryType,
    ProcessingStatus,
    SenderRole,
)
from app.pipeline.inquiries import labels
from app.routes.inquiries import InquiryOut, inquiry_details

router = APIRouter(prefix="/demo", tags=["demo"])

MAX_TEXT = 4096
# What the customer would see on her phone. A cancelled or failed answer never reached her.
SHOWN_DELIVERY = {DeliveryStatus.QUEUED, DeliveryStatus.SENDING, DeliveryStatus.SENT}
WAITING = {ProcessingStatus.PENDING, ProcessingStatus.PROCESSING}


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    # A retry of the same send is saved once.
    client_message_id: str | None = Field(default=None, max_length=64, pattern=r"^[\w-]+$")


class DemoMessage(BaseModel):
    id: int
    sender_role: SenderRole
    text: str | None
    created_at: datetime


class DemoInquiry(BaseModel):
    id: int
    type: InquiryType
    priority: InquiryPriority
    is_complete: bool
    created_at: datetime


class DemoChat(BaseModel):
    messages: list[DemoMessage]
    # A message of hers is waiting for the bot while the bot is active.
    bot_typing: bool
    # active, secretary_available or closed: when not active the bot does not answer.
    bot_mode: str
    inquiries: list[DemoInquiry]


def _prefix(user: User) -> str:
    return f"demo-{user.id}-"


def _is_demo_customer_of(customer: Customer | None, user: User) -> bool:
    return (
        customer is not None
        and customer.external_channel == CHANNEL
        and (customer.external_id or "").startswith(_prefix(user))
    )


async def _current_customer(db: AsyncSession, user: User) -> Customer | None:
    return await db.scalar(
        select(Customer)
        .where(
            Customer.external_channel == CHANNEL,
            Customer.external_id.startswith(_prefix(user), autoescape=True),
            Customer.deleted_at.is_(None),
        )
        .order_by(Customer.id.desc())
        .limit(1)
    )


async def _new_customer(db: AsyncSession, user: User) -> Customer:
    customer = Customer(
        external_channel=CHANNEL,
        external_id=f"{_prefix(user)}{uuid.uuid4().hex}",
        # A profile name is not an approved name, so the bot still asks for hers.
        profile_name=f"{user.name} (הדגמה)",
    )
    db.add(customer)
    await db.commit()
    return customer


@router.get("/chat")
async def get_chat(
    user: User = Depends(require_demo), db: AsyncSession = Depends(get_db)
) -> DemoChat:
    status = await bot_status(db, await db.scalar(select(func.now())))
    customer = await _current_customer(db, user)
    if customer is None:
        return DemoChat(messages=[], bot_typing=False, bot_mode=status.mode, inquiries=[])
    conversation_id = await db.scalar(
        select(Conversation.id)
        .where(Conversation.customer_id == customer.id, Conversation.deleted_at.is_(None))
        .order_by(Conversation.id.desc())
        .limit(1)
    )
    rows = list(
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        )
    )
    messages = [
        m
        for m in rows
        if m.sender_role == SenderRole.CUSTOMER
        or (
            m.sender_role in (SenderRole.BOT, SenderRole.SECRETARY)
            and m.delivery_status in SHOWN_DELIVERY
        )
    ]
    waiting = any(
        m.sender_role == SenderRole.CUSTOMER and m.processing_status in WAITING for m in rows
    )
    inquiries = await db.scalars(
        select(Inquiry)
        .where(Inquiry.customer_id == customer.id, Inquiry.deleted_at.is_(None))
        .order_by(Inquiry.id)
    )
    return DemoChat(
        messages=[
            DemoMessage(id=m.id, sender_role=m.sender_role, text=m.text, created_at=m.created_at)
            for m in messages
        ],
        bot_typing=waiting and status.active,
        bot_mode=status.mode,
        inquiries=[
            DemoInquiry(
                id=i.id,
                type=i.type,
                priority=i.priority,
                is_complete=i.is_complete,
                created_at=i.created_at,
            )
            for i in inquiries
        ],
    )


@router.post("/messages", status_code=202)
async def send_message(
    body: TextIn, user: User = Depends(require_demo), db: AsyncSession = Depends(get_db)
) -> None:
    customer = await _current_customer(db, user) or await _new_customer(db, user)
    external_id = f"{CHANNEL}:in:{body.client_message_id or uuid.uuid4().hex}"
    await receive_customer_message(db, customer, external_id, body.text)


@router.post("/new-conversation", status_code=204)
async def new_conversation(
    user: User = Depends(require_demo), db: AsyncSession = Depends(get_db)
) -> None:
    """Start over as a new customer. The earlier conversations stay for the test chat."""
    await _new_customer(db, user)


@router.get("/inquiries/{inquiry_id}")
async def get_inquiry(
    inquiry_id: int, user: User = Depends(require_demo), db: AsyncSession = Depends(get_db)
) -> InquiryOut:
    """The inquiry as the secretary sees it, for an inquiry of this user's demo customers."""
    inquiry = await db.get(Inquiry, inquiry_id)
    if inquiry is None or inquiry.deleted_at is not None:
        raise ApiError(404, "not_found", "No such inquiry")
    customer = await db.get(Customer, inquiry.customer_id)
    if not _is_demo_customer_of(customer, user):
        raise ApiError(404, "not_found", "No such inquiry")
    return await inquiry_details(db, inquiry)


@router.get("/labels")
async def get_labels(_: User = Depends(require_demo)) -> dict[str, Any]:
    """Hebrew names of inquiry types, details and their values."""
    return labels()
