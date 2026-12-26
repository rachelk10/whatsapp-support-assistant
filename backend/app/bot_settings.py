"""Runtime settings in the bot_settings table. A row wins over the default from app.toml."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BotSetting


async def bot_setting(db: AsyncSession, key: str, default: Any) -> Any:
    """A value from bot_settings, or the default when it is missing or empty."""
    value = await db.scalar(select(BotSetting.value).where(BotSetting.key == key))
    return default if value in (None, "") else value


async def put_bot_setting(
    db: AsyncSession, key: str, value: Any, user_id: int | None = None
) -> None:
    """Part of the caller's transaction. The caller commits."""
    statement = insert(BotSetting).values(key=key, value=value, updated_by=user_id)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[BotSetting.key],
            set_={"value": statement.excluded.value, "updated_by": user_id},
        )
    )
