"""Stage 4: handoff to the secretary, human handling, price pressure and email alerts."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.bot_hours import BOT_PERIOD
from app.bot_settings import put_bot_setting
from app.config import get_settings
from app.db.session import get_sessionmaker
from app.inbox import (
    receive_customer_message,
    record_secretary_message,
    set_human_handling,
)
from app.llm.provider import LLMUnavailable
from app.mailer import build_message
from app.models import BotSetting, Conversation, Customer, Message, Notification
from app.models.enums import (
    DeliveryStatus,
    HandoffReason,
    InquiryPriority,
    InquiryType,
    MessageDirection,
    MessageType,
    NotificationKind,
    NotificationStatus,
    ProcessingStatus,
    SenderRole,
)
from app.notifications import (
    Failure,
    queue_failure_alert,
    schedule_daily_summary,
    send_next_notification,
)
from app.outbox import send_next
from app.pipeline.schemas import Analysis, Answer, Intent
from app.templates import TemplateKey
from tests import test_pipeline as shared
from tests.fakes import analysis, answer
from tests.test_pipeline import (
    PRICE_ANSWER,
    bot_texts,
    conversation_of,
    inbound,
    inquiries,
    run,
    template,
)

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
        await receive_customer_message(db, customer, f"h{_count}", text)


pytestmark = pytest.mark.usefixtures("no_debounce")

COMPLAINT = {
    "issue_description": "הפאה הגיעה עם קשרים",
    "issue_time": "אתמול",
}


@dataclass
class Outbox:
    """An email server that keeps what it was given."""

    sent: list[tuple[str, str, str]] = field(default_factory=list)
    broken: bool = False

    async def send(self, to: str, subject: str, body: str) -> None:
        if self.broken:
            raise ConnectionError("smtp down")
        self.sent.append((to, subject, body))


@pytest.fixture
def mail(monkeypatch) -> Outbox:
    alerts = get_settings().alerts
    monkeypatch.setattr(alerts, "alert_email", "secretary@example.com")
    monkeypatch.setattr(alerts, "admin_email", "admin@example.com")
    return Outbox()


async def deliver(mail: Outbox) -> None:
    async with get_sessionmaker()() as db:
        while await send_next_notification(db, mail):
            pass


async def notifications(db) -> list[Notification]:
    db.expire_all()
    return list(await db.scalars(select(Notification).order_by(Notification.id)))


async def complain(
    cid, fake, intent=Intent.COMPLAINT, fields=COMPLAINT, text="הפאה הגיעה עם קשרים, אתמול"
):
    fake.on(Analysis, analysis(intent, fields))
    await say(cid, text)


# --- Complaints and refunds ---


async def test_a_complaint_goes_out_immediately_with_an_alert(db, llm, fake, cid, mail):
    await db.execute(update(Customer).values(display_name="דנה"))
    await db.commit()
    await complain(cid, fake)
    await run(llm)

    (inquiry,) = await inquiries(db)
    inquiry_id = inquiry.id
    assert (inquiry.type, inquiry.priority, inquiry.handoff_reason) == (
        InquiryType.COMPLAINT,
        InquiryPriority.URGENT,
        HandoffReason.COMPLAINT,
    )
    assert inquiry.details["fields"] == COMPLAINT
    assert inquiry.missing_fields == []
    assert inquiry.summary.splitlines() == [
        "תלונה · שם: דנה",
        "נרשם: מה קרה: הפאה הגיעה עם קשרים; מתי זה קרה: אתמול",
    ]
    (text,) = await bot_texts(db)
    assert text.startswith("רשמתי את הפרטים:\nמה קרה: הפאה הגיעה עם קשרים\nמתי זה קרה: אתמול\n\n")
    assert text.endswith(await template(db, TemplateKey.ESCALATION_URGENT))
    assert (await conversation_of(db)).human_handling

    (alert,) = await notifications(db)
    assert (alert.kind, alert.inquiry_id) == (NotificationKind.URGENT_INQUIRY, inquiry_id)
    await deliver(mail)
    ((to, subject, body),) = mail.sent
    assert to == "secretary@example.com"
    assert subject == "פנייה דחופה: תלונה"
    assert body == (
        "התקבלה פנייה דחופה.\n\n"
        "לקוחה: דנה\n"
        "סוג הפנייה: תלונה\n\n"
        "נרשם: מה קרה: הפאה הגיעה עם קשרים; מתי זה קרה: אתמול\n\n"
        f"לפנייה: http://localhost:8080/inquiries/{inquiry_id}"
    )
    assert (await notifications(db))[0].status == NotificationStatus.SENT
    assert (await db.get(Customer, cid)).display_name == "דנה"


async def test_a_complaint_without_details_records_what_is_missing(db, llm, fake, cid):
    await complain(cid, fake, fields={})
    await run(llm)
    (inquiry,) = await inquiries(db)
    assert inquiry.missing_fields == ["issue_description"]
    assert inquiry.summary.splitlines()[-1] == "חסר: מה קרה"
    assert await bot_texts(db) == [await template(db, TemplateKey.ESCALATION_URGENT)]


async def test_a_refund_request_is_handed_off_without_a_policy(db, llm, fake, cid):
    fields = {"order_reference": "הזמנה 1234", "issue_description": "השיער נושר"}
    await complain(
        cid, fake, Intent.REFUND_OR_WARRANTY, fields, "בהזמנה 1234 השיער נושר, אני רוצה החזר"
    )
    await run(llm)

    (inquiry,) = await inquiries(db)
    assert (inquiry.type, inquiry.priority, inquiry.handoff_reason) == (
        InquiryType.REFUND_WARRANTY,
        InquiryPriority.URGENT,
        HandoffReason.REFUND_WARRANTY,
    )
    assert inquiry.details["fields"] == fields
    (text,) = await bot_texts(db)
    assert "פרטי ההזמנה: הזמנה 1234" in text
    assert text.endswith(await template(db, TemplateKey.ESCALATION_URGENT))
    assert "Do not apologize for facts nobody has checked" in fake.calls[-1].system


async def test_a_promise_in_a_complaint_detail_is_not_repeated(db, llm, fake, cid):
    fields = {"issue_description": "אמרו לי שתקבלי החזר מלא", "issue_time": "אתמול"}
    await complain(cid, fake, fields=fields)
    await run(llm)
    (text,) = await bot_texts(db)
    assert "החזר" not in text and "מתי זה קרה: אתמול" in text
    (inquiry,) = await inquiries(db)
    assert inquiry.details["fields"]["issue_description"] == fields["issue_description"]


async def test_a_request_for_a_representative_is_urgent_without_an_apology(
    db, llm, fake, cid, mail
):
    fake.on(Analysis, analysis(Intent.REQUEST_HUMAN, customer_requests_human=True))
    await say(cid, "אפשר לדבר עם מישהי?")
    await run(llm)
    assert await bot_texts(db) == [await template(db, TemplateKey.ESCALATION)]
    (inquiry,) = await inquiries(db)
    assert inquiry.priority == InquiryPriority.URGENT
    assert [n.kind for n in await notifications(db)] == [NotificationKind.URGENT_INQUIRY]
    # A reason that is not the type is given, and nothing recorded leaves no empty block.
    await deliver(mail)
    ((_, _, body),) = mail.sent
    assert "סוג הפנייה: בקשה לדבר עם נציגה\nסיבה: " in body
    assert "\n\n\n" not in body


async def test_a_normal_handoff_sends_no_immediate_alert(db, llm, fake, cid):
    fake.on(Analysis, analysis(Intent.ORDER_STATUS))
    await say(cid, "מה עם ההזמנה שלי?")
    await run(llm)
    (inquiry,) = await inquiries(db)
    assert inquiry.priority == InquiryPriority.NORMAL
    assert inquiry.summary == "סטטוס הזמנה\nסיבת ההעברה: שאלה על הזמנה"
    assert await notifications(db) == []


# --- Price pressure ---


async def ask_price(cid, fake, text: str) -> None:
    fake.on(Analysis, analysis(Intent.PRICE_QUESTION))
    fake.on(Answer, answer("", [], found=False))
    await say(cid, text)


async def test_pressing_twice_for_a_price_hands_off(db, llm, fake, cid, prices):
    await ask_price(cid, fake, "כמה עולה פאה?")
    await run(llm)
    await ask_price(cid, fake, "רק בערך, טווח")
    await run(llm)
    assert await bot_texts(db) == [
        await template(db, TemplateKey.PRICE_RESPONSE),
        await template(db, TemplateKey.PRICE_PRESSURE),
    ]
    (inquiry,) = await inquiries(db)  # the press opens no second inquiry
    assert inquiry.handoff_reason is None
    assert not (await conversation_of(db)).human_handling

    await ask_price(cid, fake, "נו, תגידי לפחות מינימום")
    await run(llm)
    assert (await bot_texts(db))[-1] == await template(db, TemplateKey.ESCALATION)
    (inquiry,) = await inquiries(db)  # the same inquiry is handed off
    assert (inquiry.type, inquiry.handoff_reason, inquiry.priority) == (
        InquiryType.PRICE_QUESTION,
        HandoffReason.PRICE_PRESSURE,
        InquiryPriority.NORMAL,
    )
    assert inquiry.updated_after_creation
    assert len(inquiry.details["message_ids"]) == 2
    assert (await conversation_of(db)).human_handling


async def test_another_topic_in_between_starts_the_count_again(db, llm, fake, cid, prices):
    await ask_price(cid, fake, "כמה עולה פאה?")
    await run(llm)
    fake.on(Analysis, analysis(Intent.GREETING_OR_OFFTOPIC))
    fake.on(Answer, answer("בשמחה", []))
    await say(cid, "תודה")
    await run(llm)
    await ask_price(cid, fake, "ובכל זאת, כמה?")
    await run(llm)
    assert (await bot_texts(db))[-1] == await template(db, TemplateKey.PRICE_RESPONSE)


async def test_an_approved_price_is_not_pressure(db, llm, fake, cid, prices):
    for text in ("כמה עולה סירוק?", "ושוב, כמה עולה סירוק?", "רגע, כמה?"):
        fake.on(Analysis, analysis(Intent.PRICE_QUESTION))
        fake.on(Answer, answer(PRICE_ANSWER, [prices.id]))
        await say(cid, text)
        await run(llm)
    assert await bot_texts(db) == [PRICE_ANSWER] * 3
    assert not (await conversation_of(db)).human_handling


async def test_price_pressure_in_a_collection_keeps_the_details(db, llm, fake, cid, prices):
    fake.on(Analysis, analysis(Intent.PURCHASE, {"color": "black"}))
    fake.on(Answer, answer("איזה אורך תרצי?", []))
    await say(cid, "פאה שחורה")
    await run(llm)
    for text in ("כמה זה עולה?", "בערך?", "נו?"):
        await ask_price(cid, fake, text)
        await run(llm)

    partial, price = await inquiries(db)
    assert (partial.type, partial.is_complete) == (InquiryType.PURCHASE, False)
    assert partial.details["fields"]["color"] == "black"
    assert price.handoff_reason == HandoffReason.PRICE_PRESSURE
    conversation = await conversation_of(db)
    assert conversation.human_handling and conversation.current_flow is None


# --- Human handling ---


async def test_the_bot_stays_silent_in_human_handling_after_one_ack(db, llm, fake, cid):
    fake.on(Analysis, analysis(Intent.GENERAL_QUESTION))
    await say(cid, "שלום")
    conversation = await conversation_of(db)
    await record_secretary_message(db, conversation, "היי, כאן המזכירה")
    await run(llm)  # the first message: the secretary already answered

    await say(cid, "תודה, ועוד שאלה")
    await run(llm)
    await say(cid, "את שם?")
    await run(llm)

    assert await bot_texts(db) == [await template(db, TemplateKey.HANDLED_ACK)]
    assert fake.count(Analysis) == 0
    statuses = [(m.processing_status, m.extra["skip_reason"]) for m in await inbound(db)]
    assert statuses == [(ProcessingStatus.SKIPPED, "human_handling")] * 3

    # "Return to bot" and a new takeover in the same bot period: not told again.
    conversation = await conversation_of(db)
    await set_human_handling(db, conversation, False)
    conversation = await conversation_of(db)
    await set_human_handling(db, conversation, True)
    await say(cid, "שוב אני")
    await run(llm)
    assert len(await bot_texts(db)) == 1

    # The next time the bot is active, she is told once again.
    await new_bot_period(db)
    await say(cid, "ועוד פעם")
    await run(llm)
    await say(cid, "הלו?")
    await run(llm)
    assert len(await bot_texts(db)) == 2


async def new_bot_period(db) -> None:
    """As if the secretary's hours ended and the bot became active again just now."""
    now = await db.scalar(select(func.now()))
    await put_bot_setting(db, BOT_PERIOD, {"mode": "active", "since": now.isoformat()})
    await db.commit()


# --- After a handoff by the bot, before the secretary takes over ---

HOURS = "אנחנו פתוחים בימים א' עד ה'."


@pytest.fixture
async def hours(db):
    from app.models import KnowledgeDocument
    from app.models.enums import KnowledgeStatus

    document = KnowledgeDocument(
        title="שעות פתיחה", content=HOURS, category="hours", status=KnowledgeStatus.PUBLISHED
    )
    db.add(document)
    await db.commit()
    return document.id


async def handed_off(db, llm, fake, cid) -> int:
    """A complaint the bot handed to the secretary. Returns the inquiry's id."""
    await complain(cid, fake)
    await run(llm)
    (inquiry,) = await inquiries(db)
    inquiry_id = inquiry.id
    assert (await conversation_of(db)).pending_handoff_inquiry_id == inquiry_id
    return inquiry_id


async def test_after_a_handoff_the_bot_still_answers_questions(db, llm, fake, cid, hours):
    await handed_off(db, llm, fake, cid)
    fake.on(Analysis, analysis(Intent.GENERAL_QUESTION))
    fake.on(Answer, answer(HOURS, [hours]))
    await say(cid, "מה השעות?")
    await run(llm)
    assert (await bot_texts(db))[-1] == HOURS
    assert len(await inquiries(db)) == 1
    assert (await conversation_of(db)).human_handling


async def test_a_complaint_that_goes_on_is_added_to_the_same_inquiry(db, llm, fake, cid, mail):
    inquiry_id = await handed_off(db, llm, fake, cid)
    reply = "הבנתי, הוספתי את מה שכתבת לפנייה, והמזכירה תחזור אלייך."
    # The analysis gives the detail whole, rewritten with what she added.
    whole = "הפאה הגיעה עם קשרים, וגם הגוון לא נכון"
    fake.on(Analysis, analysis(Intent.COMPLAINT, {"issue_description": whole}))
    fake.on(Answer, answer(reply, []))
    await say(cid, "וגם הגוון לא נכון!")
    await run(llm)

    assert (await bot_texts(db))[-1] == reply
    (inquiry,) = await inquiries(db)
    assert inquiry.id == inquiry_id
    assert inquiry.details["fields"]["issue_description"] == whole
    # When it happened, which she did not touch, stays.
    assert inquiry.details["fields"]["issue_time"] == "אתמול"
    assert inquiry.updated_after_creation
    assert len(inquiry.details["message_ids"]) == 2
    # One alert: the secretary already has it.
    assert [n.kind for n in await notifications(db)] == [NotificationKind.URGENT_INQUIRY]
    assert "## The secretary has her inquiry" in fake.calls[-1].system


async def test_a_complaint_told_in_several_messages_reads_as_one(db, llm, fake, cid):
    """She tells the complaint in parts, and corrects a typo on the way. The secretary gets
    one detail rewritten each time, whole and without repeats, and her words as she wrote them.
    """
    # Two messages in a row are answered once.
    fake.on(Analysis, analysis(Intent.COMPLAINT, {
        "issue_description": "הפאה חזרה מתיקון ולא תוקנה נכון, למרות בקשות חוזרות",
        "issue_time": "שבוע שעבר",
    }))
    await say(cid, "אוקי, הפאה שחזרה מתיקון שבוע שעבר לא תוקנה נכון")
    await say(cid, "ביקשתי כמה פעתים")
    await run(llm)
    assert fake.count(Analysis) == 1
    assert len(await bot_texts(db)) == 1
    (inquiry,) = await inquiries(db)
    inquiry_id = inquiry.id

    # Then she adds what it was about. The analysis sees what was recorded.
    whole = (
        "הפאה של שבת חזרה מתיקון רשת קדמית ולא תוקנה נכון, למרות בקשות חוזרות"
    )
    fake.on(Analysis, analysis(Intent.COMPLAINT, {"issue_description": whole}))
    fake.on(Answer, answer("הוספתי את זה לפנייה, והמזכירה תראה.", []))
    await say(cid, "פעמים, וזה לא קרה")
    await say(cid, "אני מדברת על הפאה של שבת שהייתה צריכה תיקון רשת קדמית")
    await run(llm)
    analysed = [c for c in fake.calls if c.schema == "Analysis"][-1].user
    assert "<handed_off_inquiry>" in analysed
    assert "type: complaint" in analysed
    assert "issue_description=הפאה חזרה מתיקון" in analysed

    (inquiry,) = await inquiries(db)
    assert inquiry.id == inquiry_id
    fields = inquiry.details["fields"]
    assert fields == {"issue_description": whole, "issue_time": "שבוע שעבר"}
    # The summary shows what happened whole, once, and labels the time clearly.
    assert whole in inquiry.summary
    assert inquiry.summary.count(whole) == 1
    assert "…" not in inquiry.summary
    assert "מתי זה קרה: שבוע שעבר" in inquiry.summary
    # Her four messages stay on the inquiry word for word.
    assert len(inquiry.details["message_ids"]) == 4


async def test_a_new_request_after_a_handoff_starts_no_collection(db, llm, fake, cid):
    inquiry_id = await handed_off(db, llm, fake, cid)
    fake.on(Analysis, analysis(Intent.PURCHASE, {"color": "black"}))
    fake.on(Answer, answer("רשמתי, והמזכירה תראה גם את זה.", []))
    await say(cid, "ואני רוצה גם פאה שחורה")
    await run(llm)
    conversation = await conversation_of(db)
    assert conversation.current_flow is None
    (inquiry,) = await inquiries(db)
    assert inquiry.id == inquiry_id and inquiry.updated_after_creation


async def test_a_follow_up_that_fails_the_checks_gets_the_fixed_message(db, llm, fake, cid):
    await handed_off(db, llm, fake, cid)
    fake.on(Analysis, analysis(Intent.COMPLAINT))
    fake.on(Answer, answer("נחזיר לך את הכסף מחר.", []))
    await say(cid, "אני רוצה את הכסף בחזרה")
    await run(llm)
    assert (await bot_texts(db))[-1] == await template(db, TemplateKey.HANDLED_ACK)
    assert len(await inquiries(db)) == 1
    assert not (await conversation_of(db)).current_flow


async def test_a_model_failure_after_a_handoff_opens_no_second_inquiry(db, llm, fake, cid, mail):
    await handed_off(db, llm, fake, cid)
    fake.on(Analysis, LLMUnavailable("APITimeoutError"))
    await say(cid, "הלו?")
    await run(llm)
    assert len(await inquiries(db)) == 1
    keys = {(n.kind, n.key) for n in await notifications(db)}
    assert (NotificationKind.FAILURE, Failure.LLM_UNAVAILABLE) in keys
    assert len(keys) == 2  # the complaint's alert and the failure, nothing more


@pytest.mark.parametrize("takeover", ["writes", "presses"])
async def test_once_the_secretary_takes_over_the_bot_is_silent(db, llm, fake, cid, takeover):
    await handed_off(db, llm, fake, cid)
    conversation = await conversation_of(db)
    if takeover == "writes":
        await record_secretary_message(db, conversation, "היי, כאן המזכירה")
    else:
        await set_human_handling(db, conversation, True)
    assert (await conversation_of(db)).pending_handoff_inquiry_id is None
    calls = len(fake.calls)
    for text in ("תודה", "עוד משהו"):
        await say(cid, text)
        await run(llm)
    assert len(fake.calls) == calls
    texts = await bot_texts(db)
    if takeover == "writes":
        # One acknowledgement for the two messages, and the model is not called.
        assert texts[1:] == [await template(db, TemplateKey.HANDLED_ACK)]
    else:
        # She pressed "I'm handling it": nothing in this bot period.
        assert texts[1:] == []


async def test_a_reply_after_the_handoff_is_cancelled_if_she_takes_over_meanwhile(
    db, llm, fake, cid
):
    await handed_off(db, llm, fake, cid)

    async def secretary_presses():
        async with get_sessionmaker()() as other:
            conversation = await other.scalar(select(Conversation))
            await set_human_handling(other, conversation, True)
        return answer("הוספתי לפנייה.", [])

    fake.on(Analysis, analysis(Intent.COMPLAINT))
    fake.on(Answer, secretary_presses)
    await say(cid, "ועוד דבר")
    await run(llm)
    assert len(await bot_texts(db)) == 1
    assert await bot_texts(db, DeliveryStatus.CANCELLED) == ["הוספתי לפנייה."]


async def test_a_follow_up_message_is_sent_while_the_handoff_waits(db, llm, fake, cid):
    await handed_off(db, llm, fake, cid)
    fake.on(Analysis, analysis(Intent.COMPLAINT))
    fake.on(Answer, answer("הוספתי לפנייה.", []))
    await say(cid, "ועוד דבר")
    await run(llm)
    while await send_next(db):
        pass
    # Not cancelled as a takeover: the secretary has not taken the conversation yet.
    assert len(await bot_texts(db, DeliveryStatus.SENT)) == 2


# --- The check before sending ---


async def queued(db, conversation_id: int, **extra) -> int:
    message = Message(
        conversation_id=conversation_id,
        direction=MessageDirection.OUTBOUND,
        sender_role=SenderRole.BOT,
        type=MessageType.TEXT,
        text="תשובה",
        delivery_status=DeliveryStatus.QUEUED,
        extra=extra,
    )
    db.add(message)
    await db.commit()
    return message.id


async def status_of(db, message_id: int) -> tuple[DeliveryStatus, str | None]:
    db.expire_all()
    message = await db.get(Message, message_id)
    return message.delivery_status, message.extra.get("cancel_reason")


async def open_conversation(db, customer_id: int) -> Conversation:
    conversation = Conversation(customer_id=customer_id)
    db.add(conversation)
    await db.commit()
    return conversation


async def test_a_bot_message_is_cancelled_when_the_secretary_wrote_after_it(db, cid):
    conversation = await open_conversation(db, cid)
    answer_id = await queued(db, conversation.id)
    handoff_id = await queued(db, conversation.id, handoff=True)
    await record_secretary_message(db, conversation, "אני כאן")
    while await send_next(db):
        pass
    assert await status_of(db, answer_id) == (DeliveryStatus.CANCELLED, "secretary_wrote")
    assert await status_of(db, handoff_id) == (DeliveryStatus.CANCELLED, "secretary_wrote")


async def test_only_a_handoff_message_is_sent_in_human_handling(db, cid):
    conversation = await open_conversation(db, cid)
    answer_id = await queued(db, conversation.id)
    handoff_id = await queued(db, conversation.id, handoff=True)
    await set_human_handling(db, conversation, True)
    while await send_next(db):
        pass
    assert await status_of(db, answer_id) == (DeliveryStatus.CANCELLED, "secretary_took_over")
    assert await status_of(db, handoff_id) == (DeliveryStatus.SENT, None)


# --- Failure alerts ---


async def test_a_failure_is_emailed_at_most_once_an_hour(db, mail):
    for _ in range(3):
        await queue_failure_alert(db, Failure.SEND)
        await db.commit()
    await queue_failure_alert(db, Failure.LLM_UNAVAILABLE)
    await db.commit()
    assert [n.key for n in await notifications(db)] == [Failure.SEND, Failure.LLM_UNAVAILABLE]

    await db.execute(update(Notification).values(created_at=func.now() - timedelta(minutes=61)))
    await db.commit()
    await queue_failure_alert(db, Failure.SEND)
    await db.commit()
    assert len(await notifications(db)) == 3

    await deliver(mail)
    recipients = {to for to, _, _ in mail.sent}
    assert recipients == {"admin@example.com"}
    assert mail.sent[1][1] == "תקלה במערכת הבוט: מודל השפה לא מגיב, והפניות מועברות למזכירה"


async def test_a_model_that_does_not_respond_alerts_the_administrator(db, llm, fake, cid):
    fake.on(Analysis, LLMUnavailable("APITimeoutError"))
    await say(cid, "שלום")
    await run(llm)
    kinds = {(n.kind, n.key) for n in await notifications(db)}
    assert kinds == {
        (NotificationKind.FAILURE, Failure.LLM_UNAVAILABLE),
        (NotificationKind.URGENT_INQUIRY, None),
    }


async def test_a_message_that_could_not_be_sent_alerts_the_administrator(db, cid, monkeypatch):
    from app.channels.test_chat import TestChatAdapter

    async def broken(self, customer, message):
        raise ConnectionError("down")

    monkeypatch.setattr(TestChatAdapter, "send", broken)
    monkeypatch.setattr(get_settings().outbox, "backoff_seconds", [0])
    conversation = await open_conversation(db, cid)
    message_id = await queued(db, conversation.id)
    assert await send_next(db)
    assert await send_next(db)
    assert (await status_of(db, message_id))[0] == DeliveryStatus.FAILED
    assert [n.key for n in await notifications(db)] == [Failure.SEND]


async def test_messages_that_fail_processing_alert_the_administrator(db, llm, fake, cid):
    await say(cid, "שלום")
    limit = get_settings().pipeline.max_attempts
    await db.execute(update(Message).values(attempts=limit))
    await db.commit()
    await run(llm)
    assert [n.key for n in await notifications(db)] == [Failure.PROCESSING]
    assert (await conversation_of(db)).human_handling


# --- Sending emails ---


async def test_an_email_that_fails_is_retried_then_marked_failed(db, mail, monkeypatch):
    monkeypatch.setattr(get_settings().alerts, "backoff_seconds", [0])
    await queue_failure_alert(db, Failure.SEND)
    await db.commit()
    mail.broken = True
    await deliver(mail)
    (notification,) = await notifications(db)
    assert (notification.status, notification.attempts) == (NotificationStatus.FAILED, 2)
    assert notification.error == "ConnectionError"


async def test_without_a_recipient_the_email_is_not_sent(db, monkeypatch):
    monkeypatch.setattr(get_settings().alerts, "admin_email", "")
    await queue_failure_alert(db, Failure.SEND)
    await db.commit()
    mail = Outbox()
    await deliver(mail)
    assert mail.sent == []
    (notification,) = await notifications(db)
    assert (notification.status, notification.error) == (NotificationStatus.FAILED, "no_recipient")


async def test_a_recipient_on_the_settings_screen_wins(db, mail):
    db.add(BotSetting(key="admin_email", value="owner@example.com"))
    await queue_failure_alert(db, Failure.SEND)
    await db.commit()
    await deliver(mail)
    assert mail.sent[0][0] == "owner@example.com"


def test_an_email_header_cannot_be_injected():
    message = build_message("bot@localhost", "a@example.com", "שלום\nBcc: x@example.com", "גוף")
    assert message["Subject"] == "שלום Bcc: x@example.com"
    assert message["Bcc"] is None
    assert message.get_content().strip() == "גוף"


# --- The daily summary ---


def israel(hour: int, minute: int = 0, day: int = 24) -> datetime:
    # December: Israel is UTC+2.
    return datetime(2026, 12, day, hour - 2, minute, tzinfo=UTC)


async def test_the_daily_summary_is_queued_once_a_day(db):
    assert not await schedule_daily_summary(db, israel(8, 29))
    assert await schedule_daily_summary(db, israel(8, 30))
    assert not await schedule_daily_summary(db, israel(12))  # a restart: not again
    assert await schedule_daily_summary(db, israel(8, 31, day=25))
    keys = [n.key for n in await notifications(db)]
    assert keys == ["2026-12-24", "2026-12-25"]
    db.expire_all()
    last = await db.get(BotSetting, "last_summary_date")
    assert last.value == "2026-12-25"


async def test_the_summary_time_is_a_setting(db):
    db.add(BotSetting(key="daily_summary_time", value="18:00"))
    await db.commit()
    assert not await schedule_daily_summary(db, israel(17, 59))
    assert await schedule_daily_summary(db, israel(18))


async def test_the_daily_summary_lists_new_and_partial_inquiries_and_waiting_conversations(
    db, llm, fake, cid, mail
):
    await db.execute(update(Customer).values(display_name="דנה"))
    await db.commit()
    await complain(cid, fake)
    await run(llm)  # an urgent inquiry, and the conversation is the secretary's
    fake.on(Answer, answer("הוספתי לפנייה.", []))
    await say(cid, "עוד משהו")  # waiting for the secretary
    await run(llm)

    other = Customer(external_channel="test_chat", external_id="c2", profile_name="Rina")
    db.add(other)
    await db.commit()
    other_id = other.id
    fake.on(Analysis, analysis(Intent.PURCHASE, {"color": "black"}))
    fake.on(Answer, answer("איזה אורך?", []))
    await say(other_id, "פאה שחורה")
    await run(llm)
    await db.execute(
        update(Conversation)
        .where(Conversation.customer_id == other_id)
        .values(last_customer_message_at=func.now() - timedelta(hours=5))
    )
    await db.commit()
    from app.pipeline.inquiries import create_idle_partials

    assert await create_idle_partials(db) == 1

    assert await schedule_daily_summary(db, israel(9))
    await deliver(mail)
    summary = [m for m in mail.sent if m[1].startswith("סיכום יומי")]
    ((to, subject, body),) = summary
    assert to == "secretary@example.com" and subject == "סיכום יומי 24.12.2026"
    sections = body.split("\n\n")
    assert sections[0].startswith("פניות חדשות (1):\n- [דחוף] תלונה · דנה · ")
    assert sections[1].startswith("פניות חלקיות (1):\n- רכישת פאה · Rina · ")
    assert sections[2].startswith("שיחות שממתינות למענה (1):\n- דנה · ממתינה מאז ")
    assert "קשרים" not in body


async def test_an_empty_daily_summary_says_so(db, mail):
    assert await schedule_daily_summary(db, israel(9))
    await deliver(mail)
    ((_, _, body),) = mail.sent
    assert body == "אין פניות חדשות ואין שיחות שממתינות למענה."


async def test_a_conversation_the_secretary_answered_is_not_waiting(db, cid):
    from app.notifications import waiting_conversations

    conversation = await open_conversation(db, cid)
    await say(cid, "שלום")
    await record_secretary_message(db, conversation, "היי")
    assert await waiting_conversations(db) == []
    await say(cid, "תודה")
    assert [w.conversation_id for w in await waiting_conversations(db)] == [conversation.id]


# --- Moments worded by the model, with the fixed templates as a fallback ---


async def test_the_handoff_message_is_worded_by_the_model(db, llm, fake, cid):
    worded = "צר לי לשמוע שהפאה הגיעה עם קשרים. העברתי את זה למזכירה, והיא תחזור אלייך."
    fake.on(Answer, answer(worded, []))
    await complain(cid, fake)
    await run(llm)
    assert await bot_texts(db) == [worded]
    assert "הפאה הגיעה עם קשרים" in fake.calls[-1].system  # the recorded details
    (inquiry,) = await inquiries(db)
    assert inquiry.priority == InquiryPriority.URGENT


async def test_a_handoff_wording_with_a_promise_falls_back_to_the_template(db, llm, fake, cid):
    fake.on(Answer, answer("העברתי למזכירה, ונחזיר לך את הכסף.", []))
    await complain(cid, fake, fields={})
    await run(llm)
    assert await bot_texts(db) == [await template(db, TemplateKey.ESCALATION_URGENT)]
    assert fake.count(Answer) == 2  # rephrased once, then the template
    assert (await conversation_of(db)).human_handling


async def test_a_model_failure_while_wording_sends_the_template_and_alerts(db, llm, fake, cid):
    fake.on(Answer, LLMUnavailable("APITimeoutError"))
    await complain(cid, fake, fields={})
    await run(llm)
    assert await bot_texts(db) == [await template(db, TemplateKey.ESCALATION_URGENT)]
    keys = {n.key for n in await notifications(db)}
    assert Failure.LLM_UNAVAILABLE in keys
    assert len(await inquiries(db)) == 1


async def test_the_recorded_request_is_worded_by_the_model(db, llm, fake, cid):
    await db.execute(update(Customer).values(display_name="דנה"))
    await db.commit()
    worded = "רשמתי פאה שחורה וארוכה משיער טבעי. אפשר לתקן אותי, והמזכירה תחזור אלייך."
    fake.on(
        Analysis,
        analysis(Intent.PURCHASE, {"color": "black", "length": "long", "hair_type": "natural"}),
    )
    fake.on(Answer, answer(worded, []))
    await say(cid, "פאה שחורה ארוכה טבעית")
    await run(llm)
    assert await bot_texts(db) == [worded]
    system = fake.calls[-1].system
    assert "צבע: שחור" in system and "## Her request was recorded" in system
    (inquiry,) = await inquiries(db)
    assert inquiry.is_complete


async def test_a_price_answer_is_worded_and_presses_open_no_inquiry(db, llm, fake, cid, prices):
    first = "המחיר תלוי בפאה ובבקשה, אז המזכירה תחזור אלייך עם הצעה מדויקת."
    again = "אני מבינה שחשוב לך לדעת, אבל רק המזכירה יכולה לתת מחיר."
    for text, worded in (("כמה עולה פאה?", first), ("רק בערך?", again)):
        fake.on(Analysis, analysis(Intent.PRICE_QUESTION))
        fake.on(Answer, answer(worded, [], found=False))
        await say(cid, text)
        await run(llm)
    assert await bot_texts(db) == [first, again]
    (inquiry,) = await inquiries(db)
    assert inquiry.type == InquiryType.PRICE_QUESTION


async def test_a_price_wording_with_a_number_falls_back_to_the_template(db, llm, fake, cid, prices):
    fake.on(Analysis, analysis(Intent.PRICE_QUESTION))
    fake.on(Answer, answer('בערך 3000 ש"ח, והמזכירה תאשר.', [], found=False))
    await say(cid, "כמה עולה פאה?")
    await run(llm)
    assert await bot_texts(db) == [await template(db, TemplateKey.PRICE_RESPONSE)]
