"""Limits on failed login and MFA attempts, counted from the audit log.

The count is in the database, so it survives a restart and needs no Redis.
"""

import hashlib
from datetime import timedelta

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.config import get_settings
from app.errors import ApiError
from app.models import AuditLog


def login_key(email: str) -> str:
    """Identifies the attempted account, existing or not, without storing the typed email."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


async def check_login_allowed(db: AsyncSession, key: str, ip: str | None) -> None:
    if ip is not None:
        failures = await _failures(db, audit.LOGIN_FAILED, AuditLog.ip == ip)
        if failures >= get_settings().auth.max_failures_per_ip:
            raise _too_many()
    await _check_account(db, audit.LOGIN_FAILED, key)


async def check_mfa_allowed(db: AsyncSession, user_id: int) -> None:
    await _check_account(db, audit.MFA_FAILED, str(user_id))


async def _check_account(db: AsyncSession, action: str, entity_id: str) -> None:
    # Parallel guesses for one account wait here until the transaction ends, so a burst
    # cannot pass the limit before its failures are counted.
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(entity_id, 0))))
    failures = await _failures(db, action, AuditLog.entity_id == entity_id)
    if failures >= get_settings().auth.max_failures_per_account:
        raise _too_many()


async def _failures(db: AsyncSession, action: str, condition: ColumnElement[bool]) -> int:
    window = timedelta(minutes=get_settings().auth.failure_window_minutes)
    query = select(func.count()).where(
        AuditLog.action == action, AuditLog.created_at > func.now() - window, condition
    )
    return await db.scalar(query) or 0


def _too_many() -> ApiError:
    return ApiError(429, "too_many_attempts", "Too many failed attempts. Try again later")
