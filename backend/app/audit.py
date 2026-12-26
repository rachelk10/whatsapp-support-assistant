"""Log of sensitive actions."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog

LOGIN_FAILED = "login_failed"
MFA_FAILED = "mfa_failed"
MFA_ENABLED = "mfa_enabled"
MFA_RESET = "mfa_reset"
USER_CREATED = "user_created"
PASSWORD_CHANGED = "password_changed"
ROLE_CHANGED = "role_changed"
# The one settings change that is logged: when the bot works.
BOT_SWITCH = "bot_switch"
SCHEDULE_CHANGED = "schedule_changed"


def add_audit(
    db: AsyncSession,
    action: str,
    *,
    user_id: int | None = None,
    entity_type: str | None = None,
    entity_id: int | str | None = None,
    ip: str | None = None,
) -> None:
    """Add a record to the current transaction. The caller commits."""
    db.add(
        AuditLog(
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=None if entity_id is None else str(entity_id),
            ip=ip,
        )
    )
