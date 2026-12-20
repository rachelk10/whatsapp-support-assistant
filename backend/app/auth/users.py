"""fastapi-users wiring: password hashing, database sessions and the session cookie."""

from collections.abc import AsyncIterator

from fastapi import Depends
from fastapi_users import BaseUserManager, FastAPIUsers, IntegerIDMixin, InvalidPasswordException
from fastapi_users.authentication import AuthenticationBackend, CookieTransport
from fastapi_users.authentication.strategy.db import DatabaseStrategy
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyAccessTokenDatabase
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db
from app.models import AuthSession, User

SECONDS_PER_DAY = 24 * 60 * 60


class UserManager(IntegerIDMixin, BaseUserManager[User, int]):
    async def validate_password(self, password: str, user: object) -> None:
        minimum = get_settings().auth.min_password_length
        if len(password) < minimum:
            raise InvalidPasswordException(f"Password must have at least {minimum} characters")


def build_user_manager(db: AsyncSession) -> UserManager:
    return UserManager(SQLAlchemyUserDatabase(db, User))


async def get_user_manager(db: AsyncSession = Depends(get_db)) -> AsyncIterator[UserManager]:
    yield build_user_manager(db)


def get_session_strategy(db: AsyncSession = Depends(get_db)) -> DatabaseStrategy:
    return DatabaseStrategy(
        SQLAlchemyAccessTokenDatabase(db, AuthSession),
        lifetime_seconds=get_settings().auth.session_days * SECONDS_PER_DAY,
    )


auth_backend = AuthenticationBackend(
    name="session",
    transport=CookieTransport(
        cookie_name="wigbot_session",
        cookie_max_age=get_settings().auth.session_days * SECONDS_PER_DAY,
        cookie_secure=get_settings().cookie_secure,
        cookie_httponly=True,
        cookie_samesite="strict",
    ),
    get_strategy=get_session_strategy,
)

fastapi_users = FastAPIUsers[User, int](get_user_manager, [auth_backend])
