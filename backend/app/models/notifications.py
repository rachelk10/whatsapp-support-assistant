"""Email alerts to staff, written like the Outbox: a row first, sent by the Worker."""

from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IntPK, str_enum
from app.models.enums import NotificationKind, NotificationStatus


class Notification(Base):
    """The content is built when the email is sent, so no customer data is stored here."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index(None, "status", "next_attempt_at"),
        Index(None, "kind", "key", "created_at"),
        # One daily summary per date, even if two scans race.
        Index(
            "uq_notifications_daily_summary",
            "key",
            unique=True,
            postgresql_where=text("kind = 'daily_summary'"),
        ),
    )

    id: Mapped[IntPK]
    kind: Mapped[NotificationKind] = mapped_column(str_enum(NotificationKind, "kind"))
    # The urgent inquiry the alert is about.
    inquiry_id: Mapped[int | None] = mapped_column(ForeignKey("inquiries.id"))
    # The date of a daily summary, or the kind of a failure.
    key: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[NotificationStatus] = mapped_column(
        str_enum(NotificationStatus, "status"),
        default=NotificationStatus.QUEUED,
        server_default=NotificationStatus.QUEUED.value,
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None]
    sent_at: Mapped[datetime | None]
    # The exception class only, never the content.
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
