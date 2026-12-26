"""Conversations for the secretary: the messages, the waiting list, "I'm handling it" and
"return to bot", and "the bot was wrong"."""

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_staff
from app.db.session import get_db
from app.errors import ApiError
from app.inbox import set_human_handling
from app.models import BotMistakeReport, Conversation, Customer, Inquiry, Message, User
from app.models.enums import (
    ConversationStatus,
    DeliveryStatus,
    InquiryPriority,
    InquiryStatus,
    InquiryType,
    MessageType,
    MistakeCategory,
    SenderRole,
)
from app.notifications import waiting_conversations
from app.routes.inquiries import CustomerOut, customer_out

router = APIRouter(tags=["conversations"])


class MessageOut(BaseModel):
    id: int
    sender_role: SenderRole
    type: MessageType
    text: str | None
    created_at: datetime
    # An outgoing message that could not be sent after all attempts.
    not_sent: bool
    # Written to be sent and not sent yet.
    queued: bool
    mistake_reported: bool


class InquiryBrief(BaseModel):
    id: int
    type: InquiryType
    status: InquiryStatus
    priority: InquiryPriority
    created_at: datetime


class ConversationOut(BaseModel):
    id: int
    status: ConversationStatus
    customer: CustomerOut
    human_handling: bool
    # Handed off by the bot, and the secretary has not taken it over yet.
    handoff_pending: bool
    awaiting_human: bool
    messages: list[MessageOut]
    # Older messages exist: ask again with before=<the first message's id>.
    has_more: bool
    inquiries: list[InquiryBrief]


class WaitingOut(BaseModel):
    conversation_id: int
    customer: CustomerOut
    waiting_since: datetime
    human_handling: bool


class HandlingIn(BaseModel):
    # True: "I'm handling it". False: "return to bot".
    on: bool


class MistakeIn(BaseModel):
    category: MistakeCategory
    comment: str | None = Field(default=None, max_length=1000)


async def _conversation(db: AsyncSession, conversation_id: int) -> Conversation:
    conversation = await db.get(Conversation, conversation_id)
    if conversation is None or conversation.deleted_at is not None:
        raise ApiError(404, "not_found", "No such conversation")
    return conversation


@router.get("/conversations/waiting")
async def list_waiting(
    _: User = Depends(require_staff), db: AsyncSession = Depends(get_db)
) -> list[WaitingOut]:
    """The customer wrote and nobody answered yet, the longest wait first."""
    return [
        WaitingOut(
            conversation_id=w.conversation_id,
            customer=customer_out(w.customer),
            waiting_since=w.since,
            human_handling=w.human_handling,
        )
        for w in await waiting_conversations(db)
    ]


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: int,
    before: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> ConversationOut:
    """The latest messages, oldest first. A bot answer that was cancelled before it was sent
    is not shown."""
    conversation = await _conversation(db, conversation_id)
    customer = await db.get(Customer, conversation.customer_id)
    assert customer is not None
    query = select(Message).where(
        Message.conversation_id == conversation.id,
        Message.delivery_status.is_distinct_from(DeliveryStatus.CANCELLED),
    )
    if before is not None:
        query = query.where(Message.id < before)
    rows = list(
        await db.scalars(
            query.order_by(Message.created_at.desc(), Message.id.desc()).limit(limit + 1)
        )
    )
    has_more = len(rows) > limit
    messages = list(reversed(rows[:limit]))
    reported = set(
        await db.scalars(
            select(BotMistakeReport.message_id).where(
                BotMistakeReport.message_id.in_([m.id for m in messages])
            )
        )
    )
    inquiries = await db.scalars(
        select(Inquiry)
        .where(Inquiry.conversation_id == conversation.id, Inquiry.deleted_at.is_(None))
        .order_by(Inquiry.id)
    )
    return ConversationOut(
        id=conversation.id,
        status=conversation.status,
        customer=customer_out(customer),
        human_handling=conversation.human_handling,
        handoff_pending=conversation.pending_handoff_inquiry_id is not None,
        awaiting_human=conversation.awaiting_human,
        messages=[
            MessageOut(
                id=m.id,
                sender_role=m.sender_role,
                type=m.type,
                text=m.text,
                created_at=m.created_at,
                not_sent=m.delivery_status == DeliveryStatus.FAILED,
                queued=m.delivery_status == DeliveryStatus.QUEUED,
                mistake_reported=m.id in reported,
            )
            for m in messages
        ],
        has_more=has_more,
        inquiries=[
            InquiryBrief(
                id=i.id, type=i.type, status=i.status, priority=i.priority, created_at=i.created_at
            )
            for i in inquiries
        ],
    )


@router.post("/conversations/{conversation_id}/handling", status_code=204)
async def set_handling(
    conversation_id: int,
    body: HandlingIn,
    _: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> None:
    """ "I'm handling it" (the bot leaves the conversation) or "return to bot"."""
    conversation = await db.get(Conversation, conversation_id, with_for_update=True)
    if conversation is None or conversation.deleted_at is not None:
        raise ApiError(404, "not_found", "No such conversation")
    if conversation.status != ConversationStatus.ACTIVE:
        raise ApiError(409, "conversation_closed", "The conversation is closed")
    await set_human_handling(db, conversation, body.on)


@router.post("/messages/{message_id}/mistake", status_code=201)
async def report_mistake(
    message_id: int,
    body: MistakeIn,
    user: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> None:
    """ "The bot was wrong". The message keeps the prompt versions and the model that wrote
    it, and the report points to it and to the inquiry of the conversation."""
    message = await db.get(Message, message_id)
    if message is None or message.sender_role != SenderRole.BOT:
        raise ApiError(404, "not_found", "No such bot message")
    conversation = await db.get(Conversation, message.conversation_id)
    assert conversation is not None
    inquiry_id = conversation.pending_handoff_inquiry_id or conversation.current_inquiry_id
    comment = (body.comment or "").strip() or None
    db.add(
        BotMistakeReport(
            message_id=message.id,
            inquiry_id=inquiry_id,
            reported_by=user.id,
            category=body.category,
            comment=comment,
        )
    )
    await db.commit()
