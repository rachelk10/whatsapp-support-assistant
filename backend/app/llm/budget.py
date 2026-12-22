"""Cost estimate and the monthly cap. Enforced before every call, not only an alert."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import LLMCallLog

ISRAEL = ZoneInfo("Asia/Jerusalem")
MILLION = Decimal(1_000_000)


def estimate_cost(tokens_in: int | None, tokens_out: int | None) -> Decimal:
    settings = get_settings().llm
    cost = (
        Decimal(tokens_in or 0) * settings.input_price_per_million
        + Decimal(tokens_out or 0) * settings.output_price_per_million
    ) / MILLION
    return cost.quantize(Decimal("0.000001"))


def month_start(now: datetime) -> datetime:
    """The first moment of the current month in Israel time."""
    local = now.astimezone(ISRAEL)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def month_cost(db: AsyncSession, now: datetime) -> Decimal:
    total = await db.scalar(
        select(func.coalesce(func.sum(LLMCallLog.cost_estimate), 0)).where(
            LLMCallLog.created_at >= month_start(now)
        )
    )
    return Decimal(total)


async def budget_left(db: AsyncSession, now: datetime) -> bool:
    return await month_cost(db, now) < get_settings().llm.monthly_cost_cap
