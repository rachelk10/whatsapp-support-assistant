import time

import pyotp
import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app import audit
from app.auth.deps import require_owner, require_staff
from app.cli import CommandError, create_user, reset_mfa, set_password, set_role
from app.config import check_settings, get_settings
from app.main import create_app
from app.models import AuditLog, User
from app.models.enums import UserRole

PASSWORD = "correct horse battery"
OWNER = "owner@example.com"
SECRETARY = "secretary@example.com"
AUTH = "/api/v1/auth"


@pytest.fixture
async def secretary(db) -> User:
    return await create_user(db, SECRETARY, "Secretary", UserRole.SECRETARY, PASSWORD)


@pytest.fixture
async def owner(db) -> User:
    return await create_user(db, OWNER, "Owner", UserRole.OWNER, PASSWORD)


@pytest.fixture
async def client():
    """The real application plus two protected routes; stage 1 has none of its own."""
    app: FastAPI = create_app()

    @app.get("/staff")
    async def staff(user: User = Depends(require_staff)) -> str:
        return user.email

    @app.get("/owner")
    async def owner_only(user: User = Depends(require_owner)) -> str:
        return user.email

    async with AsyncClient(transport=ASGITransport(app), base_url="https://test") as http:
        yield http


async def log_in(client, email, password=PASSWORD):
    return await client.post(f"{AUTH}/login", json={"email": email, "password": password})


async def enable_mfa(client) -> pyotp.TOTP:
    """Uses the previous time step, so the current code is still unused afterwards."""
    totp = pyotp.TOTP((await client.post(f"{AUTH}/mfa/setup")).json()["secret"])
    response = await client.post(f"{AUTH}/mfa/enable", json={"code": totp.at(time.time() - 30)})
    assert response.status_code == 200, response.text
    return totp


def use_session(client, token: str) -> None:
    """Replace the cookie. Setting it next to the old one would leave both in the jar."""
    client.cookies.clear()
    client.cookies.set("wigbot_session", token)


async def state(client) -> str:
    return (await client.get(f"{AUTH}/me")).json()["state"]


async def test_secretary_logs_in_and_out(client, secretary):
    assert (await client.get(f"{AUTH}/me")).status_code == 401
    response = await log_in(client, " Secretary@Example.com ")
    assert response.status_code == 204
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie

    assert await state(client) == "ok"
    assert (await client.get("/staff")).status_code == 200
    assert (await client.get("/owner")).status_code == 403

    token = client.cookies["wigbot_session"]
    use_session(client, token)
    assert await state(client) == "ok"
    assert (await client.post(f"{AUTH}/logout")).status_code == 204
    use_session(client, token)
    assert (await client.get(f"{AUTH}/me")).status_code == 401


async def test_wrong_password_and_unknown_user_look_the_same(client, secretary, db):
    wrong = await log_in(client, SECRETARY, "not the password")
    unknown = await log_in(client, "nobody@example.com")
    assert wrong.status_code == unknown.status_code == 400
    assert wrong.json()["code"] == unknown.json()["code"] == "bad_credentials"
    rows = (await db.scalars(select(AuditLog).where(AuditLog.action == audit.LOGIN_FAILED))).all()
    assert len(rows) == 2
    assert all("@" not in row.entity_id for row in rows)


async def test_inactive_user_is_refused(client, secretary, db):
    await log_in(client, SECRETARY)
    await db.execute(text("UPDATE users SET is_active = false"))
    await db.commit()
    assert (await client.get("/staff")).status_code == 401
    assert (await log_in(client, SECRETARY)).status_code == 400


async def test_expired_session_is_refused(client, secretary, db):
    await log_in(client, SECRETARY)
    days = get_settings().auth.session_days
    await db.execute(
        text("UPDATE auth_sessions SET created_at = now() - make_interval(days => :d, mins => 1)"),
        {"d": days},
    )
    await db.commit()
    assert (await client.get("/staff")).status_code == 401


async def test_owner_must_complete_mfa(client, owner):
    await log_in(client, OWNER)
    assert await state(client) == "mfa_setup_required"
    assert (await client.get("/owner")).json()["code"] == "mfa_setup_required"

    totp = await enable_mfa(client)
    assert (await client.get("/owner")).status_code == 200

    # A new login needs a code, and cannot replace the secret instead.
    await log_in(client, OWNER)
    assert await state(client) == "mfa_required"
    assert (await client.get("/owner")).json()["code"] == "mfa_required"
    assert (await client.post(f"{AUTH}/mfa/setup")).status_code == 409

    code = totp.now()
    assert (await client.post(f"{AUTH}/mfa/verify", json={"code": code})).status_code == 200
    assert (await client.get("/owner")).status_code == 200

    # The same code does not work twice.
    await log_in(client, OWNER)
    replay = await client.post(f"{AUTH}/mfa/verify", json={"code": code})
    assert replay.json()["code"] == "bad_code"
    assert (await client.get("/owner")).status_code == 403


async def test_enabling_mfa_ends_other_sessions(client, owner):
    await log_in(client, OWNER)
    other = client.cookies["wigbot_session"]
    use_session(client, other)
    assert (await client.get(f"{AUTH}/me")).status_code == 200
    await log_in(client, OWNER)
    await enable_mfa(client)
    use_session(client, other)
    assert (await client.get(f"{AUTH}/me")).status_code == 401


async def test_totp_secret_is_stored_encrypted(client, owner, db):
    await log_in(client, OWNER)
    secret = (await client.post(f"{AUTH}/mfa/setup")).json()["secret"]
    stored = await db.scalar(text("SELECT totp_secret_enc FROM users"))
    assert stored and secret not in stored


async def test_login_is_blocked_after_repeated_failures(client, secretary, owner, db):
    for _ in range(get_settings().auth.max_failures_per_account):
        assert (await log_in(client, SECRETARY, "wrong password")).status_code == 400
    # Even the right password is refused, but another account is not affected.
    assert (await log_in(client, SECRETARY)).status_code == 429
    assert (await log_in(client, OWNER)).status_code == 204

    minutes = get_settings().auth.failure_window_minutes + 1
    await db.execute(
        text("UPDATE audit_log SET created_at = created_at - make_interval(mins => :m)"),
        {"m": minutes},
    )
    await db.commit()
    assert (await log_in(client, SECRETARY)).status_code == 204


async def test_login_is_blocked_per_address(client, secretary):
    for number in range(get_settings().auth.max_failures_per_ip):
        assert (await log_in(client, f"user{number}@example.com")).status_code == 400
    assert (await log_in(client, SECRETARY)).status_code == 429


async def test_mfa_is_blocked_after_repeated_failures(client, owner):
    await log_in(client, OWNER)
    totp = await enable_mfa(client)
    await log_in(client, OWNER)
    valid = {totp.at(time.time() + offset) for offset in (-60, -30, 0, 30, 60)}
    wrong = next(c for c in (f"{n:06d}" for n in range(10)) if c not in valid)
    for _ in range(get_settings().auth.max_failures_per_account):
        response = await client.post(f"{AUTH}/mfa/verify", json={"code": wrong})
        assert response.status_code == 400
    response = await client.post(f"{AUTH}/mfa/verify", json={"code": totp.now()})
    assert response.status_code == 429


async def test_validation_error_does_not_echo_the_password(client):
    response = await client.post(f"{AUTH}/login", json={"password": "hunter2-secret"})
    assert response.status_code == 422
    assert "hunter2-secret" not in response.text


async def test_create_user_rejects_bad_input(secretary, db):
    with pytest.raises(CommandError):
        await create_user(db, "SECRETARY@example.com", "Twice", UserRole.SECRETARY, PASSWORD)
    with pytest.raises(CommandError):
        await create_user(db, "new@example.com", "Short", UserRole.SECRETARY, "short")


async def test_admin_changes_end_sessions(client, secretary, db):
    await log_in(client, SECRETARY)
    await set_password(db, SECRETARY, "another long password")
    assert (await client.get("/staff")).status_code == 401
    assert (await log_in(client, SECRETARY)).status_code == 400

    await log_in(client, SECRETARY, "another long password")
    await set_role(db, SECRETARY, UserRole.OWNER)
    assert (await client.get("/staff")).status_code == 401


async def test_reset_mfa_requires_a_new_setup(client, owner, db):
    await log_in(client, OWNER)
    await enable_mfa(client)
    await reset_mfa(db, OWNER)
    assert (await client.get("/owner")).status_code == 401
    await log_in(client, OWNER)
    assert await state(client) == "mfa_setup_required"


async def test_skip_mfa_lets_the_owner_in_without_a_code(client, owner, monkeypatch):
    monkeypatch.setattr(get_settings().auth, "skip_mfa", True)
    await log_in(client, OWNER)
    assert await state(client) == "ok"
    assert (await client.get("/owner")).status_code == 200


@pytest.mark.parametrize("environment", ["staging", "prod"])
def test_skip_mfa_is_refused_outside_development(environment):
    settings = get_settings().model_copy(deep=True)
    settings.environment = environment
    settings.auth.skip_mfa = True
    with pytest.raises(RuntimeError, match="AUTH__SKIP_MFA"):
        check_settings(settings)
