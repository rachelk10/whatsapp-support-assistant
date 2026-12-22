from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.llm.budget import estimate_cost, month_start
from app.llm.provider import LLMInvalidOutput, LLMUnavailable
from app.llm.service import LLMFailed
from app.models import LLMCallLog
from app.pipeline.schemas import Analysis, Intent
from app.prompts import load_prompt
from tests.fakes import analysis

SECRET = "my phone is 0521234567"


async def call(llm):
    prompt = load_prompt("analysis")
    return await llm.call(
        purpose="analysis",
        prompt=prompt,
        system=prompt.render(business_name="x"),
        user=SECRET,
        schema=Analysis,
        conversation_id=None,
    )


async def logs(db) -> list[LLMCallLog]:
    return list(await db.scalars(select(LLMCallLog).order_by(LLMCallLog.id)))


async def test_a_call_is_logged_with_metadata_only(db, llm, fake):
    fake.on(Analysis, analysis(Intent.GENERAL_QUESTION))
    result = await call(llm)
    assert result.output.intent == Intent.GENERAL_QUESTION

    (row,) = await logs(db)
    assert row.id == result.log_id
    assert (row.purpose, row.status, row.model) == ("analysis", "ok", get_settings().llm.model)
    assert row.prompt_name == "analysis"
    assert row.prompt_version == load_prompt("analysis").version
    assert (row.tokens_in, row.tokens_out) == (1000, 100)
    assert row.cost_estimate == estimate_cost(1000, 100) > 0
    assert SECRET not in repr([getattr(row, c.key) for c in LLMCallLog.__table__.columns])


async def test_one_retry_then_success(db, llm, fake):
    fake.on(Analysis, LLMUnavailable("APITimeoutError"), analysis(Intent.UNCLEAR))
    await call(llm)
    assert [(r.status, r.error) for r in await logs(db)] == [
        ("unavailable", "APITimeoutError"),
        ("ok", None),
    ]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (LLMUnavailable("status_500"), "unavailable"),
        (LLMInvalidOutput("refusal"), "invalid_output"),
    ],
)
async def test_fails_after_the_retry(db, llm, fake, error, reason):
    fake.on(Analysis, error)
    with pytest.raises(LLMFailed) as failure:
        await call(llm)
    assert failure.value.reason == reason
    assert fake.count(Analysis) == 2
    assert len(await logs(db)) == 2


async def test_the_monthly_cap_stops_calls(db, llm, fake, monkeypatch):
    monkeypatch.setattr(get_settings().llm, "monthly_cost_cap", Decimal("1"))
    fake.on(Analysis, analysis(Intent.UNCLEAR))
    last_month = month_start(datetime.now(UTC)) - timedelta(seconds=1)
    db.add_all(
        [
            LLMCallLog(
                purpose="x",
                model="m",
                prompt_name="p",
                prompt_version="v",
                status="ok",
                cost_estimate=Decimal("5"),
                created_at=last_month,
            ),
            LLMCallLog(
                purpose="x",
                model="m",
                prompt_name="p",
                prompt_version="v",
                status="ok",
                cost_estimate=Decimal("0.6"),
            ),
        ]
    )
    await db.commit()
    await call(llm)  # 0.6 spent this month: allowed

    db.add(
        LLMCallLog(
            purpose="x",
            model="m",
            prompt_name="p",
            prompt_version="v",
            status="ok",
            cost_estimate=Decimal("0.4"),
        )
    )
    await db.commit()
    with pytest.raises(LLMFailed) as failure:
        await call(llm)
    assert failure.value.reason == "budget"
    assert fake.count(Analysis) == 1
    assert (await logs(db))[-1].status == "budget_exceeded"


def test_cost_estimate_and_month_start(monkeypatch):
    monkeypatch.setattr(get_settings().llm, "input_price_per_million", Decimal("0.40"))
    monkeypatch.setattr(get_settings().llm, "output_price_per_million", Decimal("1.60"))
    assert estimate_cost(1_000_000, 500_000) == Decimal("1.200000")
    assert estimate_cost(None, None) == 0
    # 22:30 UTC on 31 January is already 1 February in Israel.
    start = month_start(datetime(2027, 1, 31, 22, 30, tzinfo=UTC))
    assert (start.month, start.day, start.hour) == (2, 1, 0)


async def test_mark_blocked_records_codes_only(db, llm, fake):
    fake.on(Analysis, analysis(Intent.UNCLEAR))
    result = await call(llm)
    await llm.mark_blocked(result.log_id, ["money", "promise", "money"])
    (row,) = await logs(db)
    assert (row.status, row.error) == ("blocked", "answer_checks: money,promise")
