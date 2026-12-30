"""Login, logout and two-step authentication."""

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import OAuth2PasswordRequestForm
from fastapi_users.authentication.strategy.db import DatabaseStrategy
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth.deps import AuthState, Login, get_login, role_allowed_here
from app.auth.mfa import accept_code, new_secret
from app.auth.throttle import check_login_allowed, check_mfa_allowed, login_key
from app.auth.users import UserManager, auth_backend, get_session_strategy, get_user_manager
from app.db.session import get_db
from app.errors import ApiError
from app.models import AuthSession
from app.models.enums import UserRole

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)


class CodeIn(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$")


class MeOut(BaseModel):
    id: int
    name: str
    email: str
    role: UserRole
    mfa_enabled: bool
    state: AuthState


class MfaSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _me(login: Login) -> MeOut:
    user = login.user
    return MeOut(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        mfa_enabled=user.mfa_enabled,
        state=login.state,
    )


@router.post("/login", status_code=204)
async def log_in(
    body: LoginIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    manager: UserManager = Depends(get_user_manager),
    strategy: DatabaseStrategy = Depends(get_session_strategy),
) -> Response:
    """Start a session. With MFA the session is limited until a code is verified."""
    key, ip = login_key(body.email), _client_ip(request)
    await check_login_allowed(db, key, ip)
    user = await manager.authenticate(
        OAuth2PasswordRequestForm(username=body.email.strip(), password=body.password)
    )
    if user is None or not user.is_active or not role_allowed_here(user.role):
        audit.add_audit(db, audit.LOGIN_FAILED, entity_type="login", entity_id=key, ip=ip)
        await db.commit()
        raise ApiError(400, "bad_credentials", "Wrong email or password")
    return await auth_backend.login(strategy, user)


@router.post("/logout", status_code=204)
async def log_out(
    login: Login = Depends(get_login),
    strategy: DatabaseStrategy = Depends(get_session_strategy),
) -> Response:
    return await auth_backend.logout(strategy, login.user, login.session.token)


@router.get("/me")
async def me(login: Login = Depends(get_login)) -> MeOut:
    return _me(login)


@router.post("/mfa/setup")
async def mfa_setup(
    login: Login = Depends(get_login), db: AsyncSession = Depends(get_db)
) -> MfaSetupOut:
    """Create a TOTP secret. It takes effect only after /mfa/enable."""
    await db.refresh(login.user, with_for_update=True)
    if login.user.mfa_enabled:
        raise ApiError(409, "mfa_already_enabled", "Two-step authentication is already enabled")
    secret, uri = new_secret(login.user)
    await db.commit()
    return MfaSetupOut(secret=secret, otpauth_uri=uri)


async def _check_code(db: AsyncSession, login: Login, code: str, ip: str | None) -> None:
    user = login.user
    await check_mfa_allowed(db, user.id)
    # Read the user again under the lock, so one code cannot be used twice.
    await db.refresh(user, with_for_update=True)
    if not accept_code(user, code):
        audit.add_audit(
            db, audit.MFA_FAILED, user_id=user.id, entity_type="user", entity_id=user.id, ip=ip
        )
        await db.commit()
        raise ApiError(400, "bad_code", "Wrong code")
    login.session.mfa_verified = True


@router.post("/mfa/enable")
async def mfa_enable(
    body: CodeIn,
    request: Request,
    login: Login = Depends(get_login),
    db: AsyncSession = Depends(get_db),
) -> MeOut:
    """Confirm the new secret with a first code."""
    user, ip = login.user, _client_ip(request)
    if user.mfa_enabled:
        raise ApiError(409, "mfa_already_enabled", "Two-step authentication is already enabled")
    await _check_code(db, login, body.code, ip)
    user.mfa_enabled = True
    # Sessions opened with the password alone end here.
    await db.execute(
        delete(AuthSession).where(
            AuthSession.user_id == user.id, AuthSession.token != login.session.token
        )
    )
    audit.add_audit(
        db, audit.MFA_ENABLED, user_id=user.id, entity_type="user", entity_id=user.id, ip=ip
    )
    await db.commit()
    return _me(login)


@router.post("/mfa/verify")
async def mfa_verify(
    body: CodeIn,
    request: Request,
    login: Login = Depends(get_login),
    db: AsyncSession = Depends(get_db),
) -> MeOut:
    """Complete a login with a code."""
    if not login.user.mfa_enabled:
        raise ApiError(409, "mfa_not_enabled", "Two-step authentication is not enabled")
    await _check_code(db, login, body.code, _client_ip(request))
    await db.commit()
    return _me(login)
