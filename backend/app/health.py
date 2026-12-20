"""Worker heartbeat and the /health endpoint."""

import logging
from datetime import timedelta

from fastapi import APIRouter, Response
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_sessionmaker
from app.models import BotSetting

logger = logging.getLogger(__name__)
router = APIRouter()

HEARTBEAT_KEY = "worker_heartbeat"


async def record_heartbeat(db: AsyncSession) -> None:
    """Both the write and the check use the database clock, so server clocks do not matter."""
    statement = insert(BotSetting).values(key=HEARTBEAT_KEY, value={}, updated_at=func.now())
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[BotSetting.key], set_={"updated_at": func.now()}
        )
    )
    await db.commit()


async def is_worker_alive(db: AsyncSession) -> bool:
    max_age = timedelta(seconds=get_settings().worker.heartbeat_max_age_seconds)
    recent = select(BotSetting.key).where(
        BotSetting.key == HEARTBEAT_KEY, BotSetting.updated_at > func.now() - max_age
    )
    return await db.scalar(recent) is not None


@router.get("/health")
async def health(response: Response) -> dict[str, str]:
    database = worker = "down"
    try:
        async with get_sessionmaker()() as db:
            worker = "ok" if await is_worker_alive(db) else "down"
            database = "ok"
    except Exception:
        logger.exception("health check could not query the database")
    healthy = database == worker == "ok"
    response.status_code = 200 if healthy else 503
    return {"status": "ok" if healthy else "down", "database": database, "worker": worker}
