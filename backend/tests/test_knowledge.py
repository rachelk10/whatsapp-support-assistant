from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.knowledge import KnowledgeError, load_knowledge, read_records, sync_knowledge
from app.models import KnowledgeDocument


def write(directory: Path, name: str, body: str, header: str = "status: approved") -> None:
    (directory / name).write_text(f"---\n{header}\n---\n{body}", encoding="utf-8")


async def titles(db) -> list[str]:
    return [document.title for document in await load_knowledge(db)]


@pytest.fixture
def prod(monkeypatch):
    monkeypatch.setattr(get_settings(), "environment", "prod")


async def test_files_in_the_repository_are_valid(db):
    result = await sync_knowledge(db, get_settings().knowledge.directory)
    assert result.records == len(await titles(db)) > 0
    assert result.characters < get_settings().knowledge.max_characters


async def test_sync_follows_the_files(db, tmp_path):
    write(tmp_path, "care.md", "# Care\n\n## Wash\nOld\n\n## Dry\nText\n")
    await sync_knowledge(db, tmp_path)
    db.add(KnowledgeDocument(title="Manual", content="x", category="z", status="published"))
    await db.commit()

    write(tmp_path, "care.md", "## Wash\nNew\n### Detail\nMore\n")
    result = await sync_knowledge(db, tmp_path)
    assert result.removed == 1
    wash, manual = await load_knowledge(db)
    assert wash.content == "New\n### Detail\nMore"
    assert manual.title == "Manual"

    write(tmp_path, "care.md", "## Wash\nNew\n\n## Dry\nBack\n")
    await sync_knowledge(db, tmp_path)
    assert await titles(db) == ["Wash", "Dry", "Manual"]


async def test_production_refuses_dummy_files_and_changes_nothing(db, tmp_path, prod):
    write(tmp_path, "care.md", "## Wash\nReal\n")
    await sync_knowledge(db, tmp_path)
    write(tmp_path, "care.md", "## Wash\nChanged\n")
    write(tmp_path, "prices.md", "## Price\n1\n", "status: dummy")
    with pytest.raises(KnowledgeError, match=r"prices\.md"):
        await sync_knowledge(db, tmp_path)
    assert (await db.scalars(select(KnowledgeDocument.content))).all() == ["Real"]


async def test_production_does_not_load_dummy_records_already_stored(db, tmp_path, monkeypatch):
    write(tmp_path, "care.md", "## Wash\nReal\n")
    write(tmp_path, "prices.md", "## Price\n1\n", "status: dummy")
    await sync_knowledge(db, tmp_path)
    assert await titles(db) == ["Wash", "Price"]
    monkeypatch.setattr(get_settings(), "environment", "prod")
    assert await titles(db) == ["Wash"]


async def test_drafts_and_records_outside_their_dates_are_not_loaded(db, tmp_path):
    write(tmp_path, "a.md", "## Draft\nx\n", "status: draft")
    write(tmp_path, "b.md", "## Expired\nx\n", "status: approved\nvalid_until: 2020-01-01")
    write(tmp_path, "c.md", "## Future\nx\n", "status: approved\nvalid_from: 2999-01-01")
    dates = "status: approved\nvalid_from: 2020-01-01\nvalid_until: 2999-01-01"
    write(tmp_path, "d.md", "## Current\nx\n", dates)
    await sync_knowledge(db, tmp_path)
    assert await titles(db) == ["Current"]


def test_the_last_day_is_included_in_israel_time(tmp_path):
    header = "status: approved\nvalid_from: 2026-07-01\nvalid_until: 2026-07-01"
    write(tmp_path, "a.md", "## T\nx\n", header)
    (record,) = read_records(tmp_path)
    assert record.valid_from == datetime(2026, 6, 30, 21, tzinfo=UTC)
    assert record.valid_until == datetime(2026, 7, 1, 21, tzinfo=UTC)


def test_windows_line_endings_and_byte_order_mark_are_accepted(tmp_path):
    text = "---\r\nstatus: approved\r\n---\r\n## כותרת\r\nתוכן\r\n"
    (tmp_path / "a.md").write_bytes(text.encode("utf-8-sig"))
    (record,) = read_records(tmp_path)
    assert (record.title, record.content) == ("כותרת", "תוכן")


@pytest.mark.parametrize(
    ("header", "body"),
    [
        ("valid_from: 2026-01-01", "## T\nx\n"),
        ("status: published", "## T\nx\n"),
        ("status: approved\nstatsu: dummy", "## T\nx\n"),
        ("status: approved\nvalid_until: 31/12/2026", "## T\nx\n"),
        ("status: approved", "Lost text\n## T\nx\n"),
        ("status: approved", "## T\n\n## U\nx\n"),
        ("status: approved", "## T\nx\n## T\ny\n"),
    ],
)
def test_bad_files_are_rejected(tmp_path, header, body):
    write(tmp_path, "a.md", body, header)
    with pytest.raises(KnowledgeError, match=r"a\.md"):
        read_records(tmp_path)


def test_an_empty_directory_is_rejected(tmp_path):
    with pytest.raises(KnowledgeError):
        read_records(tmp_path)
