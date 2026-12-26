"""The knowledge base: Markdown files copied to the database, and what the bot may read.

The format of the files is described in knowledge_base/README.md.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import KnowledgeDocument
from app.models.enums import KnowledgeStatus

ISRAEL = ZoneInfo("Asia/Jerusalem")
FIELDS = {"status", "valid_from", "valid_until"}
MAX_CATEGORY_LENGTH = 64
MAX_TITLE_LENGTH = 300


class KnowledgeError(Exception):
    pass


class FileStatus(StrEnum):
    DUMMY = "dummy"
    DRAFT = "draft"
    APPROVED = "approved"


@dataclass(frozen=True)
class Record:
    category: str
    title: str
    content: str
    status: FileStatus
    valid_from: datetime | None
    valid_until: datetime | None

    @property
    def source_key(self) -> str:
        return f"{self.category}/{self.title}"


@dataclass(frozen=True)
class SyncResult:
    records: int
    removed: int
    characters: int


async def load_knowledge(db: AsyncSession) -> list[KnowledgeDocument]:
    """Everything the bot may rely on now. The only way knowledge reaches the model."""
    document = KnowledgeDocument
    query = (
        select(document)
        .where(
            document.status == KnowledgeStatus.PUBLISHED,
            document.hidden.is_(False),
            document.deleted_at.is_(None),
            or_(document.valid_from.is_(None), document.valid_from <= func.now()),
            or_(document.valid_until.is_(None), document.valid_until > func.now()),
        )
        .order_by(document.category, document.id)
    )
    if get_settings().environment == "prod":
        query = query.where(document.is_dummy.is_(False))
    return list(await db.scalars(query))


async def sync_knowledge(db: AsyncSession, directory: Path) -> SyncResult:
    """Make the database match the files. Records that did not come from a file stay."""
    records = read_records(directory)
    dummy_files = sorted({f"{r.category}.md" for r in records if r.status == FileStatus.DUMMY})
    if dummy_files and get_settings().environment == "prod":
        raise KnowledgeError(f"Dummy data is not allowed in production: {', '.join(dummy_files)}")

    from_files = select(KnowledgeDocument).where(KnowledgeDocument.source_key.is_not(None))
    existing = {document.source_key: document for document in await db.scalars(from_files)}
    for record in records:
        document = existing.pop(record.source_key, None)
        if document is None:
            document = KnowledgeDocument(source_key=record.source_key)
            db.add(document)
        document.title = record.title
        document.content = record.content
        document.category = record.category
        document.status = (
            KnowledgeStatus.DRAFT
            if record.status == FileStatus.DRAFT
            else KnowledgeStatus.PUBLISHED
        )
        document.is_dummy = record.status == FileStatus.DUMMY
        document.valid_from = record.valid_from
        document.valid_until = record.valid_until
        document.deleted_at = None
    removed = [document for document in existing.values() if document.deleted_at is None]
    for document in removed:
        document.deleted_at = func.now()
    await db.commit()

    loaded = await load_knowledge(db)
    return SyncResult(
        records=len(records),
        removed=len(removed),
        characters=sum(len(d.title) + len(d.content) for d in loaded),
    )


def read_records(directory: Path) -> list[Record]:
    paths = sorted(p for p in directory.glob("*.md") if p.name.lower() != "readme.md")
    records = [record for path in paths for record in _read_file(path)]
    if not records:
        # Otherwise a wrong path would erase the whole knowledge base.
        raise KnowledgeError(f"No knowledge records found in {directory}")
    return records


def _read_file(path: Path) -> list[Record]:
    def error(message: str) -> KnowledgeError:
        return KnowledgeError(f"{path.name}: {message}")

    if len(path.stem) > MAX_CATEGORY_LENGTH:
        raise error("the file name is too long")
    try:
        # utf-8-sig, because some Windows editors add a byte order mark.
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise error("the file must be saved as UTF-8") from exc
    match = re.match(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    if match is None:
        raise error("the file must start with a header between two --- lines")

    fields: dict[str, str] = {}
    for line in match[1].splitlines():
        name, _, value = (part.strip() for part in line.partition(":"))
        if name not in FIELDS or name in fields:
            raise error(f"unknown or repeated header field '{name}'")
        fields[name] = value
    try:
        status = FileStatus(fields.get("status", ""))
    except ValueError as exc:
        raise error(f"status must be one of: {', '.join(FileStatus)}") from exc
    try:
        valid_from = _start_of_day(fields.get("valid_from"))
        # The last day is included.
        valid_until = _start_of_day(fields.get("valid_until"), timedelta(days=1))
    except ValueError as exc:
        raise error("dates must look like 2026-12-31") from exc
    if valid_from and valid_until and valid_from >= valid_until:
        raise error("valid_until is before valid_from")

    intro, *sections = re.split(r"^## ", match[2], flags=re.MULTILINE)
    if any(line.strip() and not line.startswith("# ") for line in intro.splitlines()):
        raise error("there is text before the first ## heading")
    records: dict[str, Record] = {}
    for section in sections:
        title, _, content = (part.strip() for part in section.partition("\n"))
        if not title or not content:
            raise error(f"record '{title}' needs both a heading and text")
        if len(title) > MAX_TITLE_LENGTH:
            raise error(f"the heading '{title[:40]}...' is too long")
        if title in records:
            raise error(f"the heading '{title}' appears twice")
        records[title] = Record(path.stem, title, content, status, valid_from, valid_until)
    return list(records.values())


def _start_of_day(value: str | None, offset: timedelta = timedelta()) -> datetime | None:
    if value is None:
        return None
    return datetime.combine(date.fromisoformat(value) + offset, time(), ISRAEL)
