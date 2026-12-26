"""email notifications, and the price_pressure handoff reason

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REASONS = [
    "complaint",
    "refund_warranty",
    "human_requested",
    "validation_failed",
    "llm_failed",
    "unclear_x3",
    "order_status",
    "appointment_change",
    "out_of_scope",
]


def _reason_check(reasons: list[str]) -> None:
    op.drop_constraint(op.f("ck_inquiries_handoff_reason"), "inquiries", type_="check")
    values = ", ".join(f"'{reason}'" for reason in reasons)
    op.create_check_constraint(
        op.f("ck_inquiries_handoff_reason"), "inquiries", f"handoff_reason IN ({values})"
    )


def upgrade() -> None:
    _reason_check([*REASONS, "price_pressure"])
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "urgent_inquiry",
                "daily_summary",
                "failure",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("inquiry_id", sa.BigInteger(), nullable=True),
        sa.Column("key", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "sent",
                "failed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["inquiry_id"], ["inquiries.id"], name=op.f("fk_notifications_inquiry_id_inquiries")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        op.f("ix_notifications_status_next_attempt_at"),
        "notifications",
        ["status", "next_attempt_at"],
    )
    op.create_index(
        op.f("ix_notifications_kind_key_created_at"), "notifications", ["kind", "key", "created_at"]
    )
    op.create_index(
        "uq_notifications_daily_summary",
        "notifications",
        ["key"],
        unique=True,
        postgresql_where=sa.text("kind = 'daily_summary'"),
    )


def downgrade() -> None:
    op.drop_table("notifications")
    op.execute(
        "UPDATE inquiries SET handoff_reason = 'out_of_scope' "
        "WHERE handoff_reason = 'price_pressure'"
    )
    _reason_check(REASONS)
