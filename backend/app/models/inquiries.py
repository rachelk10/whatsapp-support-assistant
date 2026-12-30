"""Inquiries handed to the secretary, and records attached to them."""

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IntPK, UpdatedAt, str_enum
from app.models.enums import (
    HandoffReason,
    InquiryPriority,
    InquirySource,
    InquiryStatus,
    InquiryType,
    MistakeCategory,
    PartialReason,
)


class Inquiry(Base):
    __tablename__ = "inquiries"
    __table_args__ = (
        Index(None, "status", "priority", "created_at"),
        Index(None, "customer_id"),
        Index(None, "conversation_id"),
        Index(
            None,
            "bot_summary_due_at",
            postgresql_where=text("bot_summary_due_at IS NOT NULL"),
        ),
    )

    id: Mapped[IntPK]
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id"))
    type: Mapped[InquiryType] = mapped_column(str_enum(InquiryType, "type"))
    status: Mapped[InquiryStatus] = mapped_column(
        str_enum(InquiryStatus, "status"),
        default=InquiryStatus.NEW,
        server_default=InquiryStatus.NEW.value,
    )
    priority: Mapped[InquiryPriority] = mapped_column(
        str_enum(InquiryPriority, "priority"),
        default=InquiryPriority.NORMAL,
        server_default=InquiryPriority.NORMAL.value,
    )
    details: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    # Built from the structured fields: the fallback, and what the urgent email holds.
    summary: Mapped[str | None] = mapped_column(Text)
    # The model's own summary of the conversation for the secretary, written by the Worker
    # after the inquiry is created or changed. None: the structured summary is shown.
    bot_summary: Mapped[str | None] = mapped_column(Text)
    # Set when the inquiry changed and the model's summary should be written again.
    bot_summary_due_at: Mapped[datetime | None]
    customer_visible_status: Mapped[str | None] = mapped_column(Text)
    source: Mapped[InquirySource] = mapped_column(str_enum(InquirySource, "source"))
    handoff_reason: Mapped[HandoffReason | None] = mapped_column(
        str_enum(HandoffReason, "handoff_reason")
    )
    missing_fields: Mapped[list[str]] = mapped_column(default=list, server_default="[]")
    is_complete: Mapped[bool] = mapped_column(default=True, server_default="true")
    partial_reason: Mapped[PartialReason | None] = mapped_column(
        str_enum(PartialReason, "partial_reason")
    )
    updated_after_creation: Mapped[bool] = mapped_column(default=False, server_default="false")
    acknowledged_update_at: Mapped[datetime | None]
    # Who the request is for, when the customer writes on someone else's behalf.
    contact_for: Mapped[str | None] = mapped_column(Text)
    is_sensitive: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
    closed_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class InquiryNote(Base):
    """Internal note by the secretary. Never shown to the customer."""

    __tablename__ = "inquiry_notes"

    id: Mapped[IntPK]
    inquiry_id: Mapped[int] = mapped_column(ForeignKey("inquiries.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[CreatedAt]


class BotMistakeReport(Base):
    """Created by the "the bot was wrong" button."""

    __tablename__ = "bot_mistake_reports"

    id: Mapped[IntPK]
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    inquiry_id: Mapped[int | None] = mapped_column(ForeignKey("inquiries.id"))
    reported_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    category: Mapped[MistakeCategory] = mapped_column(str_enum(MistakeCategory, "category"))
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
