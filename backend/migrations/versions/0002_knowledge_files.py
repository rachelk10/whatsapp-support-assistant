"""knowledge records that come from files

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "knowledge_documents", sa.Column("source_key", sa.String(length=400), nullable=True)
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("is_dummy", sa.Boolean(), server_default="false", nullable=False),
    )
    op.create_unique_constraint(
        op.f("uq_knowledge_documents_source_key"), "knowledge_documents", ["source_key"]
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("uq_knowledge_documents_source_key"), "knowledge_documents", type_="unique"
    )
    op.drop_column("knowledge_documents", "is_dummy")
    op.drop_column("knowledge_documents", "source_key")
