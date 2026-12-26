"""the inquiry the bot handed off, until the secretary takes the conversation over

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations", sa.Column("pending_handoff_inquiry_id", sa.BigInteger(), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_conversations_pending_handoff_inquiry_id_inquiries"),
        "conversations",
        "inquiries",
        ["pending_handoff_inquiry_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_conversations_pending_handoff_inquiry_id_inquiries"),
        "conversations",
        type_="foreignkey",
    )
    op.drop_column("conversations", "pending_handoff_inquiry_id")
