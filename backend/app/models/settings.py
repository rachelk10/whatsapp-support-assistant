"""Knowledge base, templates, working hours, runtime settings and the LLM call log."""

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IntPK, UpdatedAt, str_enum
from app.models.enums import KnowledgeStatus, ScheduleExceptionMode


class KnowledgeDocument(Base):
    """Only published records enter the model context, through app.knowledge.load_knowledge."""

    __tablename__ = "knowledge_documents"

    id: Mapped[IntPK]
    title: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(64))
    status: Mapped[KnowledgeStatus] = mapped_column(
        str_enum(KnowledgeStatus, "status"),
        default=KnowledgeStatus.DRAFT,
        server_default=KnowledgeStatus.DRAFT.value,
    )
    # Set on records that come from a file in knowledge_base/.
    source_key: Mapped[str | None] = mapped_column(String(400), unique=True)
    # Made-up content for development. Never loaded in production.
    is_dummy: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Taken off the air by the business owner on the knowledge screen. The files decide what
    # is approved; sync-knowledge never changes this.
    hidden: Mapped[bool] = mapped_column(default=False, server_default="false")
    valid_from: Mapped[datetime | None]
    valid_until: Mapped[datetime | None]
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[UpdatedAt]
    deleted_at: Mapped[datetime | None]


class MessageTemplate(Base):
    __tablename__ = "message_templates"

    id: Mapped[IntPK]
    key: Mapped[str] = mapped_column(String(64), unique=True)
    text: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(default=True, server_default="true")
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[UpdatedAt]


class WorkHours(Base):
    """The secretary's weekly hours in Israel time. Bot hours are the complement."""

    __tablename__ = "work_hours"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("end_time > start_time", name="time_order"),
    )

    id: Mapped[IntPK]
    # Same numbering as date.weekday() in Python: Monday is 0, Sunday is 6.
    weekday: Mapped[int] = mapped_column(SmallInteger)
    start_time: Mapped[time]
    end_time: Mapped[time]


class ScheduleException(Base):
    """A holiday, vacation or Shabbat entered manually. Empty times mean whole days."""

    __tablename__ = "schedule_exceptions"
    __table_args__ = (CheckConstraint("date_to >= date_from", name="date_order"),)

    id: Mapped[IntPK]
    date_from: Mapped[date]
    date_to: Mapped[date]
    time_from: Mapped[time | None]
    time_to: Mapped[time | None]
    mode: Mapped[ScheduleExceptionMode] = mapped_column(str_enum(ScheduleExceptionMode, "mode"))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class BotSetting(Base):
    __tablename__ = "bot_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[UpdatedAt]


class LLMCallLog(Base):
    """Metadata only. Prompt and message content must never be stored here."""

    __tablename__ = "llm_call_log"
    __table_args__ = (Index(None, "created_at"),)

    id: Mapped[IntPK]
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    prompt_name: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(64))
    tokens_in: Mapped[int | None]
    tokens_out: Mapped[int | None]
    cost_estimate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[CreatedAt]
