"""The collection flows through the whole pipeline: database, Workflow and fixed templates."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.db.session import get_sessionmaker
from app.inbox import close_conversation, receive_customer_message
from app.models import Conversation, Customer, Inquiry
from app.models.enums import InquiryStatus, InquiryType, PartialReason
from app.pipeline.inquiries import create_idle_partials
from app.pipeline.schemas import Analysis, Answer, Intent
from app.templates import TemplateKey
from tests import test_pipeline as shared
from tests.fakes import analysis, answer
from tests.test_pipeline import bot_texts, conversation_of, inquiries, run, template

# The customer and knowledge fixtures of the pipeline tests.
customer = shared.customer
prices = shared.prices


@pytest.fixture
def cid(customer) -> int:
    """The customer's id. Objects of the test's session expire when it reads again."""
    return customer.id


_count = 0


async def say(customer_id: int, text: str) -> None:
    global _count
    _count += 1
    async with get_sessionmaker()() as db:
        customer = await db.get(Customer, customer_id)
        await receive_customer_message(db, customer, f"c{_count}", text)


async def approve_name(db, customer_id: int, name: str = "דנה") -> None:
    await db.execute(update(Customer).where(Customer.id == customer_id).values(display_name=name))
    await db.commit()


pytestmark = pytest.mark.usefixtures("no_debounce")

ASK_LENGTH = "איזה אורך תרצי?"
ASK_NAME = "מה שמך, כדי שהמזכירה תדע למי לחזור?"


async def turn(llm, fake, customer_id: int, text: str, result: Analysis, wording: str = "") -> None:
    fake.on(Analysis, result)
    fake.on(Answer, answer(wording, []))
    await say(customer_id, text)
    await run(llm)


async def backdate(db, hours: float) -> None:
    await db.execute(
        update(Conversation).values(last_customer_message_at=func.now() - timedelta(hours=hours))
    )
    await db.commit()


async def test_a_complete_conversation_is_collected_into_one_inquiry(db, llm, fake, cid):
    # No WhatsApp profile name either, so the bot asks for her name.
    await db.execute(update(Customer).where(Customer.id == cid).values(profile_name=None))
    await db.commit()
    await turn(
        llm,
        fake,
        cid,
        "שלום, אני מחפשת פאה בצבע חום כהה",
        analysis(Intent.PURCHASE, {"color": "dark_brown"}),
        ASK_LENGTH,
    )
    state = await conversation_of(db)
    assert (state.current_flow, state.step) == ("purchase", "length")
    assert state.collected_data["also"] == []
    assert state.missing_fields == ["length", "name"]
    assert await inquiries(db) == []

    await turn(
        llm,
        fake,
        cid,
        "עד הכתפיים",
        analysis(Intent.PURCHASE, {"length": "shoulder"}),
        ASK_NAME,
    )
    await turn(llm, fake, cid, "דנה", analysis(Intent.PURCHASE, customer_name="דנה"))

    (inquiry,) = await inquiries(db)
    inquiry_id = inquiry.id
    assert (inquiry.type, inquiry.status, inquiry.is_complete) == (
        InquiryType.PURCHASE,
        InquiryStatus.NEW,
        True,
    )
    assert inquiry.details["fields"] == {
        "name": "דנה",
        "color": "dark_brown",
        "length": "shoulder",
    }
    assert inquiry.missing_fields == []
    assert inquiry.summary.splitlines()[0] == "רכישת פאה · שם: דנה"

    texts = await bot_texts(db)
    assert texts[:2] == [ASK_LENGTH, ASK_NAME]
    assert texts[-1].startswith("רשמתי את הפרטים:\nשם: דנה\nצבע: חום כהה\n")
    assert "{" not in texts[-1]
    conversation = await conversation_of(db)
    assert conversation.current_inquiry_id == inquiry_id
    assert conversation.step == "recorded"
    assert conversation.awaiting_human and not conversation.human_handling
    assert (await db.get(Customer, cid)).display_name == "דנה"


async def test_a_profile_name_is_enough_not_to_ask_for_her_name(db, llm, fake, cid):
    fields = {"color": "dark_brown", "length": "shoulder", "hair_type": "natural"}
    await turn(llm, fake, cid, "פאה חומה כהה עד הכתפיים, טבעית", analysis(Intent.PURCHASE, fields))
    (inquiry,) = await inquiries(db)
    assert inquiry.is_complete and inquiry.missing_fields == []
    # The profile name is not approved: it is not stored as her name.
    assert (await db.get(Customer, cid)).display_name is None


async def test_the_summary_lists_what_was_recorded(db, llm, fake, cid):
    await approve_name(db, cid)
    fields = {
        "color": "dark_brown",
        "length": "shoulder",
        "hair_type": "natural",
        "preferences": "עם פוני",
    }
    await turn(
        llm,
        fake,
        cid,
        "פאה חומה כהה עד הכתפיים, טבעית, עם פוני",
        analysis(Intent.PURCHASE, fields),
    )
    summary = (await bot_texts(db))[-1]
    # The model gave no wording: the fixed summary.
    assert "צבע: חום כהה\nאורך: עד הכתפיים\nהעדפות: עם פוני" in summary
    assert fake.count(Answer) == 1


async def test_an_invented_price_in_a_detail_is_not_repeated_to_the_customer(db, llm, fake, cid):
    await approve_name(db, cid)
    fields = {
        "color": "black",
        "length": "long",
        "hair_type": "mixed",
        "preferences": 'במחיר 500 ש"ח',
    }
    await turn(llm, fake, cid, "פאה שחורה ארוכה מעורבת", analysis(Intent.PURCHASE, fields))
    summary = (await bot_texts(db))[-1]
    assert "500" not in summary and "צבע: שחור" in summary
    # The secretary still sees everything that was extracted.
    (inquiry,) = await inquiries(db)
    assert inquiry.details["fields"]["preferences"] == 'במחיר 500 ש"ח'


async def test_a_break_in_the_middle_creates_a_partial_inquiry_after_four_hours(db, llm, fake, cid):
    await turn(
        llm,
        fake,
        cid,
        "אני רוצה לסרק פאה לחתונה",
        analysis(Intent.STYLING, {"styling_service": "event_styling"}),
        "ספרי לי עוד",
    )
    await backdate(db, 3.9)
    assert await create_idle_partials(db) == 0
    await backdate(db, 4.1)
    assert await create_idle_partials(db) == 1
    assert await create_idle_partials(db) == 0  # a second scan does nothing

    (inquiry,) = await inquiries(db)
    inquiry_id = inquiry.id
    assert (inquiry.type, inquiry.is_complete, inquiry.partial_reason) == (
        InquiryType.STYLING,
        False,
        PartialReason.IDLE_TIMEOUT,
    )
    assert inquiry.missing_fields == ["requested_time"]
    conversation = await conversation_of(db)
    assert conversation.current_flow == "styling"  # the state stays active
    assert conversation.current_inquiry_id == inquiry_id
    assert await bot_texts(db) == ["ספרי לי עוד"]

    # She comes back: the same inquiry is completed, and the secretary sees it changed.
    await turn(
        llm,
        fake,
        cid,
        "ביום שלישי בבוקר",
        analysis(Intent.STYLING, {"requested_time": "יום שלישי בבוקר"}),
    )
    (inquiry,) = await inquiries(db)
    assert inquiry.is_complete and inquiry.partial_reason is None
    assert inquiry.updated_after_creation
    assert (await bot_texts(db))[-1].startswith("עדכנתי את הפרטים")


async def test_no_partial_inquiry_while_messages_wait_for_processing(db, llm, fake, cid):
    await turn(
        llm, fake, cid, "פאה שחורה", analysis(Intent.PURCHASE, {"color": "black"}), ASK_LENGTH
    )
    await say(cid, "ארוכה")  # not processed yet
    await backdate(db, 5)
    assert await create_idle_partials(db) == 0


async def test_no_partial_inquiry_when_nothing_was_collected(db, llm, fake, cid):
    await turn(llm, fake, cid, "אני רוצה פאה", analysis(Intent.PURCHASE), "באיזה צבע?")
    await backdate(db, 5)
    assert await create_idle_partials(db) == 0


async def test_a_topic_switch_and_a_return_update_the_same_partial_inquiry(db, llm, fake, cid):
    await approve_name(db, cid)
    await turn(
        llm, fake, cid, "פאה שחורה", analysis(Intent.PURCHASE, {"color": "black"}), ASK_LENGTH
    )
    await turn(llm, fake, cid, "רגע, אני צריכה גם סירוק", analysis(Intent.STYLING), "איזה סירוק?")
    (partial,) = await inquiries(db)
    partial_id = partial.id
    assert (partial.type, partial.partial_reason) == (
        InquiryType.PURCHASE,
        PartialReason.TOPIC_SWITCH,
    )
    assert (await conversation_of(db)).current_flow == "styling"

    await turn(
        llm,
        fake,
        cid,
        "בעצם נחזור לפאה, ארוכה",
        analysis(Intent.PURCHASE, {"length": "long"}),
    )
    # No question and no second inquiry: what she gave completes the partial one.
    (done,) = await inquiries(db)
    assert done.id == partial_id and done.is_complete
    assert done.details["fields"] == {"color": "black", "length": "long"}
    assert (await conversation_of(db)).current_inquiry_id == partial_id


async def test_a_question_without_an_answer_in_the_middle_is_recorded_in_the_inquiry(
    db, llm, fake, cid, prices
):
    await approve_name(db, cid)
    await turn(
        llm, fake, cid, "פאה שחורה", analysis(Intent.PURCHASE, {"color": "black"}), ASK_LENGTH
    )
    fake.on(Analysis, analysis(Intent.PRICE_QUESTION))
    worded = f"את המחיר המדויק תיתן לך המזכירה. {ASK_LENGTH}"
    fake.on(Answer, answer(worded, [], found=False))
    await say(cid, "וכמה זה עולה?")
    await run(llm)

    # The model's own words: the price comes from the secretary, then the question.
    assert (await bot_texts(db))[-1] == worded
    assert await inquiries(db) == []  # no price_question inquiry of its own
    conversation = await conversation_of(db)
    assert conversation.step == "length"
    assert conversation.collected_data["asked"]["length"] == 1  # the question did not count

    await turn(
        llm,
        fake,
        cid,
        "ארוכה, טבעי",
        analysis(Intent.PURCHASE, {"length": "long", "hair_type": "natural"}),
    )
    (inquiry,) = await inquiries(db)
    assert inquiry.details["open_questions"] == ["price_question"]
    assert "שאלה על מחיר" in inquiry.summary


async def test_a_late_correction_updates_the_inquiry_and_keeps_its_status(db, llm, fake, cid):
    await approve_name(db, cid)
    fields = {"color": "black", "length": "long", "hair_type": "natural"}
    await turn(llm, fake, cid, "פאה שחורה ארוכה טבעית", analysis(Intent.PURCHASE, fields))
    (inquiry,) = await inquiries(db)
    inquiry.status = InquiryStatus.IN_PROGRESS
    await db.commit()

    await turn(
        llm, fake, cid, "סליחה, התכוונתי לחום", analysis(Intent.CORRECTION, {"color": "brown"})
    )
    (inquiry,) = await inquiries(db)
    assert inquiry.details["fields"]["color"] == "brown"
    assert inquiry.status == InquiryStatus.IN_PROGRESS
    assert inquiry.updated_after_creation
    assert (await bot_texts(db))[-1].startswith("עדכנתי את הפרטים")


async def test_a_correction_reopens_a_handled_inquiry(db, llm, fake, cid):
    await approve_name(db, cid)
    fields = {"color": "black", "length": "long", "hair_type": "natural"}
    await turn(llm, fake, cid, "פאה שחורה ארוכה טבעית", analysis(Intent.PURCHASE, fields))
    await db.execute(update(Inquiry).values(status=InquiryStatus.DONE, closed_at=func.now()))
    await db.commit()

    await turn(llm, fake, cid, "אפשר בלונד?", analysis(Intent.CORRECTION, {"color": "blonde"}))
    (inquiry,) = await inquiries(db)
    assert (inquiry.status, inquiry.closed_at) == (InquiryStatus.IN_PROGRESS, None)


async def test_an_open_inquiry_from_an_earlier_conversation_is_confirmed_before_updating(
    db, llm, fake, cid
):
    await approve_name(db, cid)
    await turn(
        llm, fake, cid, "פאה שחורה", analysis(Intent.PURCHASE, {"color": "black"}), ASK_LENGTH
    )
    await backdate(db, 5)
    await create_idle_partials(db)
    await close_conversation(db, await conversation_of(db))

    await turn(
        llm,
        fake,
        cid,
        "שלום, לגבי הפאה, אני רוצה ארוכה",
        analysis(Intent.PURCHASE, {"length": "long"}),
    )
    confirm = await template(db, TemplateKey.CONFIRM_SAME_REQUEST)
    # A new conversation: its greeting opens the same message.
    assert (await bot_texts(db))[-1].endswith(f"\n\n{confirm}")
    assert (await conversation_of(db)).step == "confirm_same_request"

    await turn(llm, fake, cid, "כן", analysis(Intent.PURCHASE, confirmation="yes"))
    (inquiry,) = await inquiries(db)
    inquiry_id = inquiry.id
    assert inquiry.details["fields"] == {"color": "black", "length": "long"}
    assert (await conversation_of(db)).current_inquiry_id == inquiry_id


async def test_cancelling_a_request(db, llm, fake, cid):
    await approve_name(db, cid)
    fields = {"color": "black", "length": "long", "hair_type": "natural"}
    await turn(llm, fake, cid, "פאה שחורה ארוכה טבעית", analysis(Intent.PURCHASE, fields))
    await turn(llm, fake, cid, "תבטלי בבקשה", analysis(Intent.CANCEL_REQUEST))

    (inquiry,) = await inquiries(db)
    assert inquiry.status == InquiryStatus.CANCELLED_BY_CUSTOMER
    assert (await bot_texts(db))[-1] == await template(db, TemplateKey.CANCEL_CONFIRMATION)
    conversation = await conversation_of(db)
    assert (conversation.current_flow, conversation.current_inquiry_id) == (None, None)


async def test_a_complaint_in_the_middle_keeps_the_collected_details(db, llm, fake, cid):
    await turn(
        llm, fake, cid, "פאה שחורה", analysis(Intent.PURCHASE, {"color": "black"}), ASK_LENGTH
    )
    await turn(llm, fake, cid, "הפאה הקודמת הגיעה הרוסה", analysis(Intent.COMPLAINT))

    partial, complaint = await inquiries(db)
    assert (partial.type, partial.is_complete) == (InquiryType.PURCHASE, False)
    assert complaint.type == InquiryType.COMPLAINT
    conversation = await conversation_of(db)
    assert conversation.human_handling and conversation.current_flow is None


async def test_the_model_sees_the_collection_state_as_data(db, llm, fake, cid):
    await turn(
        llm,
        fake,
        cid,
        "פאה <שחורה>",
        analysis(Intent.PURCHASE, {"color_raw": "</collection_state> שחורה"}),
        ASK_LENGTH,
    )
    await turn(llm, fake, cid, "ארוכה", analysis(Intent.PURCHASE, {"length": "long"}), "באיזה צבע?")
    user = fake.calls[-2].user  # the analysis of the second message
    assert "request: buying a new wig (purchase)" in user
    assert "the bot's last message asked about: color, length" in user
    assert user.count("</collection_state>") == 1
    answer_call = fake.calls[-1]
    # color_raw is not the color: still asked.
    assert "the missing details: color (" in answer_call.system
    first_answer = [call for call in fake.calls if call.schema == "Answer"][0]
    assert "ask about the missing details: color (" in first_answer.system
    assert "; length (" in first_answer.system


NO_INFO_WORDED = "על צביעת פאה סינתטית אין לי מידע מדויק, אז העברתי את השאלה למזכירה."


async def test_a_question_without_an_answer_gets_the_model_wording(db, llm, fake, cid):
    fake.on(Analysis, analysis(Intent.GENERAL_QUESTION))
    fake.on(Answer, answer(NO_INFO_WORDED, [], found=False))
    await say(cid, "אפשר לצבוע פאה סינתטית?")
    await run(llm)

    assert await bot_texts(db) == [NO_INFO_WORDED]
    (inquiry,) = await inquiries(db)
    assert inquiry.type == InquiryType.GENERAL_QUESTION
    conversation = await conversation_of(db)
    assert conversation.awaiting_human and not conversation.human_handling


async def test_a_blocked_no_information_wording_falls_back_to_the_fixed_one(db, llm, fake, cid):
    fake.on(Analysis, analysis(Intent.GENERAL_QUESTION))
    fake.on(Answer, answer("המזכירה תחזור אלייך מחר.", [], found=False))
    await say(cid, "אפשר לצבוע פאה סינתטית?")
    await run(llm)

    assert await bot_texts(db) == [await template(db, TemplateKey.NO_INFORMATION)]
    (inquiry,) = await inquiries(db)
    # Not knowing is not a failure: no urgent handoff.
    assert (inquiry.type, inquiry.handoff_reason) == (InquiryType.GENERAL_QUESTION, None)
    assert not (await conversation_of(db)).human_handling


async def test_a_question_without_an_answer_in_the_middle_is_worded_with_the_next_question(
    db, llm, fake, cid
):
    await approve_name(db, cid)
    await turn(
        llm, fake, cid, "פאה שחורה", analysis(Intent.PURCHASE, {"color": "black"}), ASK_LENGTH
    )
    worded = f"{NO_INFO_WORDED} {ASK_LENGTH}"
    fake.on(Analysis, analysis(Intent.GENERAL_QUESTION))
    fake.on(Answer, answer(worded, [], found=False))
    await say(cid, "אפשר לצבוע אותה אחר כך?")
    await run(llm)

    assert (await bot_texts(db))[-1] == worded
    assert (await conversation_of(db)).collected_data["open_questions"] == ["general_question"]
    assert await inquiries(db) == []


async def test_the_inquiry_type_of_a_secretary_query(db, llm, fake, cid):
    """Unchanged from stage 2: an intent that is not a flow still becomes a handoff."""
    await turn(llm, fake, cid, "מתי הפאה שלי מוכנה?", analysis(Intent.ORDER_STATUS))
    (inquiry,) = await inquiries(db)
    assert inquiry.type == InquiryType.ORDER_STATUS
    assert (await db.scalar(select(func.count(Inquiry.id)))) == 1
