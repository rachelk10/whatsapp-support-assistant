"""Whether the bot may answer now. The single source of truth for bot hours.

Everything that needs the answer (processing, sending, the secretary interface) calls
is_bot_active, and no other code looks at hours.
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession


async def is_bot_active(db: AsyncSession, now: datetime) -> bool:
    """Stage 2: always active. Work hours, exceptions and the manual switch come in stage 5."""
    return True
