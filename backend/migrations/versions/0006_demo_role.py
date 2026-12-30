"""a demo role for the demo screen outside production

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _role_check(roles: list[str]) -> None:
    op.drop_constraint(op.f("ck_users_role"), "users", type_="check")
    values = ", ".join(f"'{role}'" for role in roles)
    op.create_check_constraint(op.f("ck_users_role"), "users", f"role IN ({values})")


def upgrade() -> None:
    _role_check(["secretary", "owner", "demo"])


def downgrade() -> None:
    # Other tables refer to users, so demo users are switched off rather than deleted.
    op.execute("UPDATE users SET role = 'secretary', is_active = false WHERE role = 'demo'")
    _role_check(["secretary", "owner"])
