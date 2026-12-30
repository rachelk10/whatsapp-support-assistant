"""Inquiries for the secretary: the list, the details, status, notes and the status the bot
may tell the customer."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_staff
from app.db.session import get_db
from app.errors import ApiError
from app.models import Customer, Inquiry, InquiryNote, Message, User
from app.models.enums import (
    HandoffReason,
    InquiryPriority,
    InquiryStatus,
    InquiryType,
    MessageType,
    PartialReason,
    SenderRole,
)
from app.pipeline.inquiries import OPEN_STATUSES, shown_fields
from app.routes.common import Page, Paging, paging

router = APIRouter(prefix="/inquiries", tags=["inquiries"])

# The system sets new, and the bot sets cancelled_by_customer. The secretary sets the rest.
SECRETARY_STATUSES = {
    InquiryStatus.IN_PROGRESS,
    InquiryStatus.WAITING_CUSTOMER,
    InquiryStatus.DONE,
    InquiryStatus.CLOSED_NO_RESPONSE,
}
CLOSED_STATUSES = {
    InquiryStatus.DONE,
    InquiryStatus.CLOSED_NO_RESPONSE,
    InquiryStatus.CANCELLED_BY_CUSTOMER,
}


class CustomerOut(BaseModel):
    id: int
    # The approved name, else the profile name of the channel.
    name: str | None
    phone: str | None


class InquiryItem(BaseModel):
    id: int
    type: InquiryType
    status: InquiryStatus
    priority: InquiryPriority
    customer: CustomerOut
    summary: str | None
    is_complete: bool
    updated_after_creation: bool
    conversation_id: int | None
    created_at: datetime


class NoteOut(BaseModel):
    id: int
    author: str
    text: str
    created_at: datetime


class CustomerMessageOut(BaseModel):
    id: int
    type: MessageType
    text: str | None
    created_at: datetime


class OtherInquiryOut(BaseModel):
    id: int
    type: InquiryType
    priority: InquiryPriority


class InquiryOut(InquiryItem):
    handoff_reason: HandoffReason | None
    partial_reason: PartialReason | None
    # The collected details by name; their Hebrew names are in GET /labels.
    fields: dict[str, Any]
    missing_fields: list[str]
    contact_for: str | None
    customer_visible_status: str | None
    is_sensitive: bool
    closed_at: datetime | None
    notes: list[NoteOut]
    # What she wrote about this inquiry, word for word: the bot's summary has only the
    # details it recorded, and an inquiry handed to the secretary may record none.
    customer_messages: list[CustomerMessageOut]
    # Her other open inquiries, urgent first, so that one call can handle them all.
    other_open: list[OtherInquiryOut]


class StatusIn(BaseModel):
    status: InquiryStatus


class InquiryIn(BaseModel):
    # What the bot may tell her when she asks about this inquiry. None: nothing.
    customer_visible_status: str | None = Field(max_length=300)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def customer_out(customer: Customer) -> CustomerOut:
    return CustomerOut(
        id=customer.id,
        name=customer.display_name or customer.profile_name,
        phone=customer.phone_e164,
    )


def _item(inquiry: Inquiry, customer: Customer) -> dict[str, Any]:
    return {
        "id": inquiry.id,
        "type": inquiry.type,
        "status": inquiry.status,
        "priority": inquiry.priority,
        "customer": customer_out(customer),
        # The model's summary when it was written, else the one built from the details.
        "summary": inquiry.bot_summary or inquiry.summary,
        "is_complete": inquiry.is_complete,
        "updated_after_creation": inquiry.updated_after_creation,
        "conversation_id": inquiry.conversation_id,
        "created_at": inquiry.created_at,
    }


@router.get("")
async def list_inquiries(
    status: list[InquiryStatus] = Query(default=[]),
    priority: InquiryPriority | None = None,
    inquiry_type: InquiryType | None = Query(None, alias="type"),
    q: str | None = Query(None, max_length=100),
    page: Paging = Depends(paging),
    _: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> Page[InquiryItem]:
    """Open urgent inquiries first, then the newest."""
    conditions = [Inquiry.deleted_at.is_(None)]
    if status:
        conditions.append(Inquiry.status.in_(status))
    if priority is not None:
        conditions.append(Inquiry.priority == priority)
    if inquiry_type is not None:
        conditions.append(Inquiry.type == inquiry_type)
    if q and q.strip():
        term = f"%{q.strip()}%"
        digits = "".join(c for c in q if c.isdigit())
        matches = [Customer.display_name.ilike(term), Customer.profile_name.ilike(term)]
        if len(digits) >= 3:
            # 050-1234567 and +97250... both find the same number.
            matches.append(Customer.phone_e164.contains(digits.removeprefix("0")))
        conditions.append(or_(*matches))
    base = select(Inquiry, Customer).join(Customer, Customer.id == Inquiry.customer_id)
    base = base.where(*conditions)
    total = await db.scalar(select(func.count()).select_from(base.subquery()))
    urgent_open = case(
        (
            (Inquiry.priority == InquiryPriority.URGENT) & Inquiry.status.not_in(CLOSED_STATUSES),
            0,
        ),
        else_=1,
    )
    rows = await db.execute(
        base.order_by(urgent_open, Inquiry.created_at.desc(), Inquiry.id.desc())
        .offset(page.offset)
        .limit(page.page_size)
    )
    items = [InquiryItem(**_item(inquiry, customer)) for inquiry, customer in rows]
    return Page(items=items, total=total or 0, page=page.page, page_size=page.page_size)


async def _inquiry(db: AsyncSession, inquiry_id: int, *, lock: bool = False) -> Inquiry:
    inquiry = await db.get(Inquiry, inquiry_id, with_for_update=lock)
    if inquiry is None or inquiry.deleted_at is not None:
        raise ApiError(404, "not_found", "No such inquiry")
    return inquiry


async def inquiry_details(db: AsyncSession, inquiry: Inquiry) -> InquiryOut:
    customer = await db.get(Customer, inquiry.customer_id)
    assert customer is not None
    notes = await db.execute(
        select(InquiryNote, User.name)
        .join(User, User.id == InquiryNote.user_id)
        .where(InquiryNote.inquiry_id == inquiry.id)
        .order_by(InquiryNote.created_at, InquiryNote.id)
    )
    message_ids = [i for i in inquiry.details.get("message_ids", []) if isinstance(i, int)]
    messages = (
        await db.scalars(
            select(Message)
            .where(
                Message.id.in_(message_ids),
                Message.sender_role == SenderRole.CUSTOMER,
            )
            .order_by(Message.created_at, Message.id)
        )
        if message_ids
        else []
    )
    others = await db.scalars(
        select(Inquiry)
        .where(
            Inquiry.customer_id == inquiry.customer_id,
            Inquiry.id != inquiry.id,
            Inquiry.status.in_(OPEN_STATUSES),
            Inquiry.deleted_at.is_(None),
        )
        .order_by(case((Inquiry.priority == InquiryPriority.URGENT, 0), else_=1), Inquiry.id)
    )
    return InquiryOut(
        **_item(inquiry, customer),
        handoff_reason=inquiry.handoff_reason,
        partial_reason=inquiry.partial_reason,
        fields=shown_fields(inquiry.details.get("fields", {})),
        missing_fields=inquiry.missing_fields,
        contact_for=inquiry.contact_for,
        customer_visible_status=inquiry.customer_visible_status,
        is_sensitive=inquiry.is_sensitive,
        closed_at=inquiry.closed_at,
        notes=[
            NoteOut(id=note.id, author=name, text=note.text, created_at=note.created_at)
            for note, name in notes
        ],
        customer_messages=[
            CustomerMessageOut(id=m.id, type=m.type, text=m.text, created_at=m.created_at)
            for m in messages
        ],
        other_open=[OtherInquiryOut(id=o.id, type=o.type, priority=o.priority) for o in others],
    )


@router.get("/{inquiry_id}")
async def get_inquiry(
    inquiry_id: int, _: User = Depends(require_staff), db: AsyncSession = Depends(get_db)
) -> InquiryOut:
    return await inquiry_details(db, await _inquiry(db, inquiry_id))


@router.patch("/{inquiry_id}/status")
async def change_status(
    inquiry_id: int,
    body: StatusIn,
    _: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> InquiryOut:
    if body.status not in SECRETARY_STATUSES:
        raise ApiError(422, "status_not_allowed", "The system sets this status")
    inquiry = await _inquiry(db, inquiry_id, lock=True)
    inquiry.status = body.status
    # A closed inquiry can be reopened.
    inquiry.closed_at = func.now() if body.status in CLOSED_STATUSES else None
    await db.commit()
    await db.refresh(inquiry)
    return await inquiry_details(db, inquiry)


@router.patch("/{inquiry_id}")
async def update_inquiry(
    inquiry_id: int,
    body: InquiryIn,
    _: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> InquiryOut:
    inquiry = await _inquiry(db, inquiry_id, lock=True)
    text = (body.customer_visible_status or "").strip()
    inquiry.customer_visible_status = text or None
    await db.commit()
    await db.refresh(inquiry)
    return await inquiry_details(db, inquiry)


@router.post("/{inquiry_id}/notes", status_code=201)
async def add_note(
    inquiry_id: int,
    body: NoteIn,
    user: User = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> NoteOut:
    """An internal note. The customer never sees it."""
    inquiry = await _inquiry(db, inquiry_id)
    note = InquiryNote(inquiry_id=inquiry.id, user_id=user.id, text=body.text.strip())
    db.add(note)
    await db.commit()
    await db.refresh(note)
    return NoteOut(id=note.id, author=user.name, text=note.text, created_at=note.created_at)
