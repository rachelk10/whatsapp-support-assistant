"""Administration commands. Users are added only here, never through the API.

    python -m app.cli create-user --email a@example.com --name "Name" --role owner
    python -m app.cli set-password --email a@example.com
    python -m app.cli set-role --email a@example.com --role secretary
    python -m app.cli create-user --email a@example.com --name "Name" --role demo  (not in prod)
    python -m app.cli reset-mfa --email a@example.com
    python -m app.cli sync-knowledge

Passwords are prompted for, or read from standard input with --password-stdin.
"""

import argparse
import asyncio
import getpass
import sys

from fastapi_users import InvalidPasswordException
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth.deps import role_allowed_here
from app.auth.users import build_user_manager
from app.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.knowledge import KnowledgeError, sync_knowledge
from app.models import AuthSession, User
from app.models.enums import UserRole


class CommandError(Exception):
    pass


async def create_user(
    db: AsyncSession, email: str, name: str, role: UserRole, password: str
) -> User:
    _check_role(role)
    email = _normalize_email(email)
    if await db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise CommandError("A user with this email already exists")
    user = User(
        email=email, name=name, role=role, hashed_password=await _hash_password(db, password)
    )
    db.add(user)
    await db.flush()
    audit.add_audit(db, audit.USER_CREATED, entity_type="user", entity_id=user.id)
    await db.commit()
    return user


async def set_password(db: AsyncSession, email: str, password: str) -> None:
    user = await _find_user(db, email)
    user.hashed_password = await _hash_password(db, password)
    await _end_sessions(db, user)
    audit.add_audit(db, audit.PASSWORD_CHANGED, entity_type="user", entity_id=user.id)
    await db.commit()


async def set_role(db: AsyncSession, email: str, role: UserRole) -> None:
    _check_role(role)
    user = await _find_user(db, email)
    user.role = role
    await _end_sessions(db, user)
    audit.add_audit(db, audit.ROLE_CHANGED, entity_type="user", entity_id=user.id)
    await db.commit()


async def reset_mfa(db: AsyncSession, email: str) -> None:
    """For a lost phone. The user enrols again at the next login."""
    user = await _find_user(db, email)
    user.mfa_enabled = False
    user.totp_secret_enc = None
    user.totp_last_step = None
    await _end_sessions(db, user)
    audit.add_audit(db, audit.MFA_RESET, entity_type="user", entity_id=user.id)
    await db.commit()


async def update_knowledge(db: AsyncSession) -> None:
    settings = get_settings().knowledge
    try:
        result = await sync_knowledge(db, settings.directory)
    except KnowledgeError as exc:
        raise CommandError(str(exc)) from exc
    print(
        f"{result.records} records in the files, {result.removed} removed from the database, "
        f"{result.characters} characters available to the bot"
    )
    if result.characters > settings.max_characters:
        print(f"Warning: the knowledge base is larger than {settings.max_characters} characters")


def _check_role(role: UserRole) -> None:
    if not role_allowed_here(role):
        raise CommandError("The demo role is not allowed in production")


def _normalize_email(email: str) -> str:
    try:
        return TypeAdapter(EmailStr).validate_python(email.strip()).lower()
    except ValidationError as exc:
        raise CommandError("The email address is not valid") from exc


async def _find_user(db: AsyncSession, email: str) -> User:
    query = (
        select(User)
        .where(func.lower(User.email) == email.strip().lower())
        .with_for_update()
        # Overwrite a copy already loaded in this session, which may be out of date.
        .execution_options(populate_existing=True)
    )
    user = await db.scalar(query)
    if user is None:
        raise CommandError("There is no user with this email")
    return user


async def _hash_password(db: AsyncSession, password: str) -> str:
    manager = build_user_manager(db)
    try:
        await manager.validate_password(password, None)
    except InvalidPasswordException as exc:
        raise CommandError(str(exc.reason)) from exc
    return manager.password_helper.hash(password)


async def _end_sessions(db: AsyncSession, user: User) -> None:
    await db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise CommandError("The passwords do not match")
    return password


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("create-user", "set-password", "set-role", "reset-mfa"):
        command = commands.add_parser(name)
        command.add_argument("--email", required=True)
        if name == "create-user":
            command.add_argument("--name", required=True)
        if name in ("create-user", "set-role"):
            command.add_argument("--role", required=True, choices=[r.value for r in UserRole])
        if name in ("create-user", "set-password"):
            command.add_argument("--password-stdin", action="store_true")
    commands.add_parser("sync-knowledge")
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> None:
    async with get_sessionmaker()() as db:
        match args.command:
            case "create-user":
                password = _read_password(args.password_stdin)
                await create_user(db, args.email, args.name, UserRole(args.role), password)
            case "set-password":
                await set_password(db, args.email, _read_password(args.password_stdin))
            case "set-role":
                await set_role(db, args.email, UserRole(args.role))
            case "reset-mfa":
                await reset_mfa(db, args.email)
            case "sync-knowledge":
                await update_knowledge(db)
    await get_engine().dispose()


def main() -> None:
    try:
        asyncio.run(_run(_parse_args()))
    except CommandError as exc:
        sys.exit(f"Error: {exc}")
    print("Done")


if __name__ == "__main__":
    main()
