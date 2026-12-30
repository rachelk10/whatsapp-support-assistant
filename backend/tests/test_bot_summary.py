"""The model's own summary of an inquiry for the secretary, written by the Worker."""

import pytest
from sqlalchemy import func, update

from app.config import get_settings
from app.db.session import get_sessionmaker
from app.llm.provider import LLMUnavailable
from app.models import Inquiry
from app.pipeline.bot_summary import summarize_next
from app.pipeline.schemas import Analysis, InquirySummary, Intent
from tests import test_pipeline as shared
from tests.fakes import analysis
from tests.test_handoff import say
from tests.test_pipeline import inquiries, run

customer = shared.customer

pytestmark = pytest.mark.usefixtures("no_debounce", "no_summary_delay")

SUMMARY = "הלקוחה ביקשה לדבר עם חני לבירור, ואחר כך שאלה אם הפאה שלה מוכנה."


@pytest.fixture
def no_summary_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings().workflow, "bot_summary_delay_seconds", 0)


@pytest.fixture
def cid(customer) -> int:
    return customer.id


async def handed_off_with_a_question(llm, fake, cid) -> None:
    """The conversation from the secretary's report: a request for Chani, then a question
    about her wig that no recorded detail holds."""
    fake.on(
        Analysis,
        analysis(Intent.REQUEST_HUMAN, customer_requests_human=True),
        analysis(Intent.ORDER_STATUS),
    )
    await say(cid, "אני מחפשת את חני לברור")
    await run(llm)
    await say(cid, "מה עם הפאה שלי? היא מוכנה?")
    await run(llm)


async def test_the_summary_is_written_from_the_whole_conversation(db, llm, fake, cid):
    await handed_off_with_a_question(llm, fake, cid)
    (inquiry,) = await inquiries(db)
    assert inquiry.bot_summary_due_at is not None
    structured = inquiry.summary

    fake.on(InquirySummary, InquirySummary(text=SUMMARY))
    assert await summarize_next(db, llm)
    assert not await summarize_next(db, llm)

    (inquiry,) = await inquiries(db)
    assert inquiry.bot_summary == SUMMARY
    assert inquiry.bot_summary_due_at is None
    # The summary built from the details stays, for the urgent email and as a fallback.
    assert inquiry.summary == structured
    # The later question reached the model, as data.
    (call,) = [c for c in fake.calls if c.schema == "InquirySummary"]
    assert "customer: מה עם הפאה שלי? היא מוכנה?" in call.user
    assert "<conversation>" in call.user and "<inquiry>" in call.user


async def test_a_new_message_asks_for_a_new_summary(db, llm, fake, cid):
    fake.on(Analysis, analysis(Intent.REQUEST_HUMAN, customer_requests_human=True))
    await say(cid, "אני מחפשת את חני")
    await run(llm)
    fake.on(InquirySummary, InquirySummary(text="ראשון"))
    await summarize_next(db, llm)

    fake.on(Analysis, analysis(Intent.ORDER_STATUS))
    await say(cid, "מה עם הפאה שלי?")
    await run(llm)
    (inquiry,) = await inquiries(db)
    assert inquiry.bot_summary_due_at is not None

    fake.on(InquirySummary, InquirySummary(text="שני"))
    await summarize_next(db, llm)
    (inquiry,) = await inquiries(db)
    assert inquiry.bot_summary == "שני"


async def test_a_model_failure_leaves_the_structured_summary(db, llm, fake, cid):
    await handed_off_with_a_question(llm, fake, cid)
    fake.on(InquirySummary, LLMUnavailable("timeout"))
    assert await summarize_next(db, llm)
    (inquiry,) = await inquiries(db)
    assert inquiry.bot_summary is None
    assert inquiry.bot_summary_due_at is None
    assert inquiry.summary


async def test_a_change_while_the_model_writes_asks_again(db, llm, fake, cid):
    await handed_off_with_a_question(llm, fake, cid)

    async def changed_meanwhile() -> InquirySummary:
        async with get_sessionmaker()() as other:
            await other.execute(update(Inquiry).values(bot_summary_due_at=func.clock_timestamp()))
            await other.commit()
        return InquirySummary(text="ישן")

    fake.on(InquirySummary, changed_meanwhile)
    await summarize_next(db, llm)
    (inquiry,) = await inquiries(db)
    # The older summary is not written over the newer change, which is still due.
    assert inquiry.bot_summary is None
    assert inquiry.bot_summary_due_at is not None


async def test_an_empty_summary_falls_back(db, llm, fake, cid):
    await handed_off_with_a_question(llm, fake, cid)
    fake.on(InquirySummary, InquirySummary(text="  \n "))
    await summarize_next(db, llm)
    (inquiry,) = await inquiries(db)
    assert inquiry.bot_summary is None
