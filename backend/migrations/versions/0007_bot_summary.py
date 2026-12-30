"""the model's summary of an inquiry for the secretary

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("inquiries", sa.Column("bot_summary", sa.Text(), nullable=True))
    op.add_column(
        "inquiries", sa.Column("bot_summary_due_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_inquiries_bot_summary_due_at",
        "inquiries",
        ["bot_summary_due_at"],
        postgresql_where=sa.text("bot_summary_due_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_inquiries_bot_summary_due_at", table_name="inquiries")
    op.drop_column("inquiries", "bot_summary_due_at")
    op.drop_column("inquiries", "bot_summary")
