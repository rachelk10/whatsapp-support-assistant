"""Customers, conversations, messages and their attachments."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IntPK, UpdatedAt, str_enum
from app.models.enums import (
    ConversationStatus,
    DeliveryStatus,
    MessageDirection,
    MessageType,
    ProcessingStatus,
    SenderRole,
)


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("phone_e164 IS NOT NULL OR external_id IS NOT NULL", name="has_identifier"),
        CheckConstraint(
            "external_id IS NULL OR external_channel IS NOT NULL", name="external_id_has_channel"
        ),
        # Unique among customers that were not deleted, so a deleted customer can write again.
        Index(
            None,
            "phone_e164",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            None,
            "external_channel",
            "external_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[IntPK]
    phone_e164: Mapped[str | None] = mapped_column(String(16))
    external_id: Mapped[str | None] = mapped_column(String(200))
    external_channel: Mapped[str | None] = mapped_column(String(32))
    # The channel's profile name is not an approved name; display_name is.
    profile_name: Mapped[str | None] = mapped_column(String(200))
    display_name: Mapped[str | None] = mapped_column(String(200))
    is_blocked: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
    deleted_at: Mapped[datetime | None]


class Conversation(Base):
    """The entire conversation state lives here, never in process memory."""

    __tablename__ = "conversations"
    __table_args__ = (
        # Two messages arriving together must not open two conversations.
        Index(
            "uq_conversations_active_customer",
            "customer_id",
            unique=True,
            postgresql_where=text("status = 'active' AND deleted_at IS NULL"),
        ),
        Index(None, "customer_id"),
    )

    id: Mapped[IntPK]
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    status: Mapped[ConversationStatus] = mapped_column(
        str_enum(ConversationStatus, "status"),
        default=ConversationStatus.ACTIVE,
        server_default=ConversationStatus.ACTIVE.value,
    )
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    human_handling: Mapped[bool] = mapped_column(default=False, server_default="false")
    last_handoff_ack_at: Mapped[datetime | None]
    last_after_hours_check_at: Mapped[datetime | None]
    last_customer_message_at: Mapped[datetime | None]
    awaiting_human: Mapped[bool] = mapped_column(default=False, server_default="false")
    summary: Mapped[str | None] = mapped_column(Text)
    current_flow: Mapped[str | None] = mapped_column(String(32))
    step: Mapped[str | None] = mapped_column(String(64))
    collected_data: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    missing_fields: Mapped[list[str]] = mapped_column(default=list, server_default="[]")
    clarification_attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    current_inquiry_id: Mapped[int | None] = mapped_column(
        ForeignKey("inquiries.id", use_alter=True)
    )
    # The bot handed this inquiry to the secretary, and she has not taken the conversation
    # over yet (written or pressed "I'm handling it"). Until then the bot keeps answering,
    # and adds what the customer writes to this inquiry. human_handling is on meanwhile.
    pending_handoff_inquiry_id: Mapped[int | None] = mapped_column(
        ForeignKey("inquiries.id", use_alter=True)
    )
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
    deleted_at: Mapped[datetime | None]


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index(None, "processing_status", "created_at"),
        Index(None, "conversation_id", "created_at"),
    )

    id: Mapped[IntPK]
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"))
    direction: Mapped[MessageDirection] = mapped_column(str_enum(MessageDirection, "direction"))
    sender_role: Mapped[SenderRole] = mapped_column(str_enum(SenderRole, "sender_role"))
    type: Mapped[MessageType] = mapped_column(str_enum(MessageType, "type"))
    text: Mapped[str | None] = mapped_column(Text)
    attachment_id: Mapped[int | None] = mapped_column(ForeignKey("attachments.id", use_alter=True))
    # The channel's id. Unique, so a message delivered twice is stored once.
    external_message_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    # Set on incoming messages only.
    processing_status: Mapped[ProcessingStatus | None] = mapped_column(
        str_enum(ProcessingStatus, "processing_status")
    )
    processing_started_at: Mapped[datetime | None]
    # Set on outgoing messages only.
    delivery_status: Mapped[DeliveryStatus | None] = mapped_column(
        str_enum(DeliveryStatus, "delivery_status")
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None]
    sent_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # "metadata" is reserved on SQLAlchemy models; the column keeps the documented name.
    extra: Mapped[dict[str, Any]] = mapped_column("metadata", default=dict, server_default="{}")
    created_at: Mapped[CreatedAt]


class Attachment(Base):
    """The file itself is in private storage; only its key is stored here."""

    __tablename__ = "attachments"

    id: Mapped[IntPK]
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    inquiry_id: Mapped[int | None] = mapped_column(ForeignKey("inquiries.id"), index=True)
    storage_key: Mapped[str] = mapped_column(String(500), unique=True)
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[CreatedAt]
    deleted_at: Mapped[datetime | None]
