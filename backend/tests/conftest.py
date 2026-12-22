"""Tests run against a real PostgreSQL database that is rebuilt by the migrations."""

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "dev")
os.environ["ENCRYPTION_KEY"] = Fernet.generate_key().decode()

from app.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import get_engine, get_sessionmaker  # noqa: E402
from app.llm.service import LLMService  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.fakes import FakeProvider  # noqa: E402


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config(Path(__file__).parent.parent / "alembic.ini")


@pytest.fixture(scope="session", autouse=True)
def migrated(alembic_config: Config) -> Iterator[None]:
    name = make_url(os.environ["DATABASE_URL"]).database or ""
    # The tests erase every table.
    assert name.endswith("_test"), "DATABASE_URL must point to a database named *_test"
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")
    yield


@pytest.fixture(scope="session", autouse=True)
async def close_engine() -> AsyncIterator[None]:
    yield
    await get_engine().dispose()


@pytest.fixture(autouse=True)
async def clean_tables() -> None:
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    async with get_engine().begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    # https, because the session cookie is Secure.
    transport = ASGITransport(create_app())
    async with AsyncClient(transport=transport, base_url="https://test") as http:
        yield http


@pytest.fixture
def fake() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def llm(fake: FakeProvider) -> LLMService:
    return LLMService(fake, get_sessionmaker())


@pytest.fixture
def no_debounce(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings().pipeline, "debounce_seconds", 0)
