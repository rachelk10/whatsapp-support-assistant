"""Who is logged in, whether MFA was completed, and role checks."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.users import fastapi_users
from app.config import get_settings
from app.db.session import get_db
from app.errors import ApiError
from app.models import AuthSession, User
from app.models.enums import UserRole


class AuthState(StrEnum):
    OK = "ok"
    MFA_REQUIRED = "mfa_required"
    MFA_SETUP_REQUIRED = "mfa_setup_required"


@dataclass
class Login:
    user: User
    session: AuthSession

    @property
    def state(self) -> AuthState:
        if get_settings().auth.skip_mfa:
            return AuthState.OK
        if self.user.mfa_enabled:
            return AuthState.OK if self.session.mfa_verified else AuthState.MFA_REQUIRED
        if self.user.role == UserRole.OWNER:
            return AuthState.MFA_SETUP_REQUIRED
        return AuthState.OK


async def get_login(
    user_token: tuple[User, str] = Depends(
        fastapi_users.authenticator.current_user_token(active=True)
    ),
    db: AsyncSession = Depends(get_db),
) -> Login:
    """A valid session, possibly before MFA. Only the authentication routes use it directly."""
    user, token = user_token
    session = await db.get(AuthSession, token)
    if session is None:
        raise ApiError(401, "http_401", "Unauthorized")
    return Login(user, session)


def require_role(*roles: UserRole) -> Callable[..., User]:
    """Dependency for every protected route: a full login (MFA included) and one of the roles."""

    async def check(login: Login = Depends(get_login)) -> User:
        if not role_allowed_here(login.user.role):
            raise ApiError(403, "forbidden", "Not allowed for this role")
        if login.state != AuthState.OK:
            raise ApiError(403, login.state.value, "Two-step authentication is not complete")
        if login.user.role not in roles:
            raise ApiError(403, "forbidden", "Not allowed for this role")
        return login.user

    return check


require_staff = require_role(UserRole.SECRETARY, UserRole.OWNER)
require_owner = require_role(UserRole.OWNER)
# The owner may open the demo screen too, to see what the demo user sees.
require_demo = require_role(UserRole.DEMO, UserRole.OWNER)


def role_allowed_here(role: UserRole) -> bool:
    """The demo role exists for the demo screen, which production does not have."""
    return not (role == UserRole.DEMO and get_settings().environment == "prod")
