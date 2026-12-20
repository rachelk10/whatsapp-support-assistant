"""Interface users, their login sessions and the log of sensitive actions."""

from fastapi_users_db_sqlalchemy import SQLAlchemyBaseUserTable
from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IntPK, UpdatedAt, str_enum
from app.models.enums import UserRole


class User(SQLAlchemyBaseUserTable[int], Base):
    """email, hashed_password, is_active, is_superuser and is_verified come from fastapi-users."""

    __tablename__ = "users"

    id: Mapped[IntPK]
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[UserRole] = mapped_column(str_enum(UserRole, "role"))
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    totp_secret_enc: Mapped[str | None] = mapped_column(String(500))
    # Time step of the last accepted code, so that a code cannot be used twice.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class AuthSession(Base):
    """A login session. Matches the access token table that fastapi-users expects."""

    __tablename__ = "auth_sessions"

    token: Mapped[str] = mapped_column(String(43), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mfa_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[CreatedAt]


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index(None, "action", "created_at"),)

    id: Mapped[IntPK]
    # Empty when the action was done by an administration command.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[CreatedAt]
