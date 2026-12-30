"""Stage 5: the API of the secretary interface. Permissions, filters, and what each action
changes."""

from datetime import date, timedelta

import pytest
from sqlalchemy import func, select, update

from app.config import get_settings
from app.inbox import RECEIVED_MODE
from app.knowledge import load_knowledge
from app.models import (
    AuditLog,
    BotMistakeReport,
    Conversation,
    Customer,
    Inquiry,
    KnowledgeDocument,
    Message,
)
from app.models.enums import (
    DeliveryStatus,
    InquiryPriority,
    InquirySource,
    InquiryStatus,
    InquiryType,
    KnowledgeStatus,
    MessageDirection,
    MessageType,
    ProcessingStatus,
    SenderRole,
    UserRole,
)
from tests.test_test_chat import log_in_as

API = "/api/v1"


@pytest.fixture(autouse=True)
def skip_mfa(monkeypatch):
    monkeypatch.setattr(get_settings().auth, "skip_mfa", True)


@pytest.fixture
async def secretary(client, db):
    await log_in_as(client, db, UserRole.SECRETARY)


@pytest.fixture
async def owner(client, db):
    await log_in_as(client, db, UserRole.OWNER)


async def make_customer(db, name: str, phone: str | None = None) -> Customer:
    customer = Customer(
        external_channel="test_chat",
        external_id=name,
        profile_name=name,
        phone_e164=phone,
    )
    db.add(customer)
    await db.flush()
    return customer


async def make_conversation(db, customer: Customer, **values) -> Conversation:
    conversation = Conversation(customer_id=customer.id, **values)
    db.add(conversation)
    await db.flush()
    return conversation


def message(conversation: Conversation, role: SenderRole, text: str, **values) -> Message:
    inbound = role == SenderRole.CUSTOMER
    return Message(
        conversation_id=conversation.id,
        direction=MessageDirection.INBOUND if inbound else MessageDirection.OUTBOUND,
        sender_role=role,
        type=MessageType.TEXT,
        text=text,
        processing_status=values.pop(
            "processing_status", ProcessingStatus.DONE if inbound else None
        ),
        delivery_status=values.pop("delivery_status", None if inbound else DeliveryStatus.SENT),
        **values,
    )


def inquiry(customer: Customer, conversation=None, **values) -> Inquiry:
    return Inquiry(
        customer_id=customer.id,
        conversation_id=conversation.id if conversation else None,
        type=values.pop("type", InquiryType.PURCHASE),
        status=values.pop("status", InquiryStatus.NEW),
        priority=values.pop("priority", InquiryPriority.NORMAL),
        source=InquirySource.BOT,
        details=values.pop("details", {"fields": {"color": "black"}}),
        **values,
    )


# --- Permissions ---


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/inquiries"),
        ("get", "/conversations/waiting"),
        ("get", "/bot/status"),
        ("get", "/bot/work-hours"),
        ("get", "/bot/exceptions"),
        ("get", "/labels"),
    ],
)
async def test_the_secretary_reaches_her_screens(client, secretary, method, path):
    assert (await getattr(client, method)(API + path)).status_code == 200


@pytest.mark.parametrize("path", ["/bot/settings", "/knowledge", "/costs"])
async def test_only_the_owner_reaches_settings_knowledge_and_costs(client, db, secretary, path):
    assert (await client.get(API + path)).status_code == 403


async def test_nothing_without_login(client):
    for path in ("/inquiries", "/conversations/waiting", "/bot/status"):
        assert (await client.get(API + path)).status_code == 401


# --- Inquiries ---


async def test_the_inquiry_list_puts_open_urgent_ones_first(client, db, secretary):
    dana = await make_customer(db, "דנה", "+972501234567")
    rina = await make_customer(db, "רינה")
    db.add(inquiry(dana))
    db.add(inquiry(rina, priority=InquiryPriority.URGENT, type=InquiryType.COMPLAINT))
    db.add(inquiry(rina, priority=InquiryPriority.URGENT, status=InquiryStatus.DONE))
    db.add(inquiry(dana, status=InquiryStatus.IN_PROGRESS))
    await db.commit()

    page = (await client.get(f"{API}/inquiries")).json()
    assert page["total"] == 4
    first = page["items"][0]
    assert (first["type"], first["priority"]) == ("complaint", "urgent")
    assert first["customer"]["name"] == "רינה"

    by_status = (await client.get(f"{API}/inquiries?status=new&status=in_progress")).json()
    assert by_status["total"] == 3
    urgent = (await client.get(f"{API}/inquiries?priority=urgent")).json()
    assert urgent["total"] == 2
    assert (await client.get(f"{API}/inquiries?q=דנה")).json()["total"] == 2
    assert (await client.get(f"{API}/inquiries?q=050-1234567")).json()["total"] == 2
    second = (await client.get(f"{API}/inquiries?page=2&page_size=3")).json()
    assert (len(second["items"]), second["total"]) == (1, 4)


async def test_the_secretary_handles_an_inquiry(client, db, secretary):
    dana = await make_customer(db, "דנה")
    row = inquiry(dana)
    db.add(row)
    await db.commit()
    path = f"{API}/inquiries/{row.id}"

    details = (await client.get(path)).json()
    assert details["fields"] == {"color": "black"}
    assert details["notes"] == []

    done = (await client.patch(f"{path}/status", json={"status": "done"})).json()
    assert done["status"] == "done" and done["closed_at"] is not None
    reopened = (await client.patch(f"{path}/status", json={"status": "in_progress"})).json()
    assert reopened["closed_at"] is None
    for status in ("new", "cancelled_by_customer"):
        response = await client.patch(f"{path}/status", json={"status": status})
        assert response.status_code == 422

    note = await client.post(f"{path}/notes", json={"text": "  התקשרתי, לא ענתה  "})
    assert note.status_code == 201
    assert note.json()["text"] == "התקשרתי, לא ענתה"
    assert note.json()["author"] == UserRole.SECRETARY.value

    visible = {"customer_visible_status": "הפאה בצביעה"}
    assert (await client.patch(path, json=visible)).json()["customer_visible_status"] == (
        "הפאה בצביעה"
    )
    cleared = await client.patch(path, json={"customer_visible_status": " "})
    assert cleared.json()["customer_visible_status"] is None
    assert len((await client.get(path)).json()["notes"]) == 1


async def test_a_missing_inquiry(client, secretary):
    assert (await client.get(f"{API}/inquiries/999")).status_code == 404


async def test_the_inquiry_shows_her_own_words(client, db, secretary):
    """A handed-off inquiry may record no details: her messages, word for word, are there."""
    customer = await make_customer(db, "דנה")
    conversation = await make_conversation(db, customer)
    first = message(conversation, SenderRole.CUSTOMER, "מה עם ההזמנה שלי?")
    bot = message(conversation, SenderRole.BOT, "העברתי למזכירה")
    later = message(conversation, SenderRole.CUSTOMER, "הזמנתי פאה חלקה לפני חודש")
    unrelated = message(conversation, SenderRole.CUSTOMER, "שאלה אחרת")
    db.add_all([first, bot, later, unrelated])
    await db.flush()
    item = inquiry(
        customer,
        conversation,
        type=InquiryType.ORDER_STATUS,
        details={"fields": {}, "message_ids": [first.id, bot.id, later.id]},
    )
    db.add(item)
    await db.commit()

    details = (await client.get(f"{API}/inquiries/{item.id}")).json()
    assert [m["text"] for m in details["customer_messages"]] == [
        "מה עם ההזמנה שלי?",
        "הזמנתי פאה חלקה לפני חודש",
    ]

    # A collected inquiry keeps no message ids: its details are the fields.
    collected = inquiry(customer, conversation)
    db.add(collected)
    await db.commit()
    assert (await client.get(f"{API}/inquiries/{collected.id}")).json()["customer_messages"] == []


async def test_the_inquiry_hides_repeats_and_shows_her_other_open_inquiries(
    client, db, secretary
):
    customer = await make_customer(db, "רבקה")
    purchase = inquiry(
        customer,
        details={"fields": {"color": "brown", "color_raw": "חום", "length": "short"}},
    )
    complaint = inquiry(customer, type=InquiryType.COMPLAINT, priority=InquiryPriority.URGENT)
    done = inquiry(customer, type=InquiryType.STYLING, status=InquiryStatus.DONE)
    db.add_all([purchase, complaint, done])
    await db.commit()

    details = (await client.get(f"{API}/inquiries/{purchase.id}")).json()
    # Her word for the color is the color itself: shown once.
    assert details["fields"] == {"color": "brown", "length": "short"}
    assert details["other_open"] == [
        {"id": complaint.id, "type": "complaint", "priority": "urgent"}
    ]

    # A word that adds to the color stays.
    purchase.details = {"fields": {"color": "brown", "color_raw": "חום עם גוונים בהירים"}}
    await db.commit()
    fields = (await client.get(f"{API}/inquiries/{purchase.id}")).json()["fields"]
    assert fields["color_raw"] == "חום עם גוונים בהירים"


# --- Conversations ---


async def test_a_conversation_in_pages_without_cancelled_answers(client, db, secretary):
    dana = await make_customer(db, "דנה")
    conversation = await make_conversation(db, dana)
    for n in range(5):
        db.add(message(conversation, SenderRole.CUSTOMER, f"הודעה {n}"))
    db.add(message(conversation, SenderRole.BOT, "בוטל", delivery_status=DeliveryStatus.CANCELLED))
    db.add(message(conversation, SenderRole.BOT, "לא נשלח", delivery_status=DeliveryStatus.FAILED))
    db.add(inquiry(dana, conversation))
    await db.commit()
    path = f"{API}/conversations/{conversation.id}"

    page = (await client.get(f"{path}?limit=3")).json()
    assert [m["text"] for m in page["messages"]] == ["הודעה 3", "הודעה 4", "לא נשלח"]
    assert page["messages"][-1]["not_sent"] is True
    assert page["has_more"] is True
    assert len(page["inquiries"]) == 1
    older = (await client.get(f"{path}?limit=3&before={page['messages'][0]['id']}")).json()
    assert [m["text"] for m in older["messages"]] == ["הודעה 0", "הודעה 1", "הודעה 2"]
    assert older["has_more"] is False


async def test_handling_and_return_to_bot(client, db, secretary):
    conversation = await make_conversation(db, await make_customer(db, "דנה"))
    await db.commit()
    path = f"{API}/conversations/{conversation.id}"
    assert (await client.post(f"{path}/handling", json={"on": True})).status_code == 204
    assert (await client.get(path)).json()["human_handling"] is True
    assert (await client.post(f"{path}/handling", json={"on": False})).status_code == 204
    assert (await client.get(path)).json()["human_handling"] is False

    await db.execute(update(Conversation).values(status="closed"))
    await db.commit()
    assert (await client.post(f"{path}/handling", json={"on": True})).status_code == 409


async def test_the_bot_was_wrong(client, db, secretary):
    conversation = await make_conversation(db, await make_customer(db, "דנה"))
    question = message(conversation, SenderRole.CUSTOMER, "כמה עולה?")
    reply = message(conversation, SenderRole.BOT, '100 ש"ח', extra={"model": "m"})
    db.add_all([question, reply])
    await db.commit()

    body = {"category": "wrong_info", "comment": "אין מחיר כזה"}
    assert (await client.post(f"{API}/messages/{reply.id}/mistake", json=body)).status_code == 201
    assert (
        await client.post(f"{API}/messages/{question.id}/mistake", json=body)
    ).status_code == 404
    (report,) = list(await db.scalars(select(BotMistakeReport)))
    assert (report.message_id, report.comment) == (reply.id, "אין מחיר כזה")
    page = (await client.get(f"{API}/conversations/{conversation.id}")).json()
    assert [m["mistake_reported"] for m in page["messages"]] == [False, True]


async def test_the_waiting_list(client, db, secretary):
    """Oldest first: human handling, a message that came while the secretary was available,
    and not a message the bot is about to answer or already answered."""
    handled = await make_conversation(db, await make_customer(db, "דנה"), human_handling=True)
    waited = await make_conversation(db, await make_customer(db, "רינה"))
    busy = await make_conversation(db, await make_customer(db, "שרה"))
    answered = await make_conversation(db, await make_customer(db, "לאה"))
    pending = ProcessingStatus.PENDING
    db.add_all(
        [
            message(
                waited,
                SenderRole.CUSTOMER,
                "א",
                processing_status=pending,
                extra={RECEIVED_MODE: "secretary_available"},
            ),
            message(
                busy,
                SenderRole.CUSTOMER,
                "ב",
                processing_status=pending,
                extra={RECEIVED_MODE: "active"},
            ),
            message(answered, SenderRole.CUSTOMER, "ג"),
        ]
    )
    await db.flush()
    db.add(message(handled, SenderRole.CUSTOMER, "ד"))
    await db.commit()
    await db.execute(
        update(Message)
        .where(Message.conversation_id == waited.id)
        .values(created_at=func.now() - timedelta(hours=1))
    )
    await db.commit()

    rows = (await client.get(f"{API}/conversations/waiting")).json()
    assert [(r["conversation_id"], r["human_handling"]) for r in rows] == [
        (waited.id, False),
        (handled.id, True),
    ]
    assert rows[0]["customer"]["name"] == "רינה"


# --- When the bot works ---


async def test_the_manual_switch_is_logged(client, db, secretary):
    status = (await client.put(f"{API}/bot/secretary-off", json={"on": True})).json()
    assert (status["active"], status["reason"], status["secretary_off_today"]) == (
        True,
        "manual_switch",
        True,
    )
    off = (await client.put(f"{API}/bot/secretary-off", json={"on": False})).json()
    assert off["secretary_off_today"] is False
    actions = [a.entity_id for a in await db.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert actions[-2:] == ["on", "off"]


async def test_work_hours_replace_the_week(client, db, secretary):
    week = [
        {"weekday": 6, "start_time": "09:00", "end_time": "13:00"},
        {"weekday": 6, "start_time": "16:00", "end_time": "19:00"},
        {"weekday": 0, "start_time": "09:00", "end_time": "17:00"},
    ]
    saved = (await client.put(f"{API}/bot/work-hours", json=week)).json()
    assert [(r["weekday"], r["start_time"]) for r in saved] == [
        (0, "09:00:00"),
        (6, "09:00:00"),
        (6, "16:00:00"),
    ]
    overlap = [week[0], {"weekday": 6, "start_time": "12:00", "end_time": "14:00"}]
    assert (await client.put(f"{API}/bot/work-hours", json=overlap)).status_code == 422
    backwards = [{"weekday": 1, "start_time": "17:00", "end_time": "09:00"}]
    assert (await client.put(f"{API}/bot/work-hours", json=backwards)).status_code == 422
    assert len((await client.get(f"{API}/bot/work-hours")).json()) == 3
    changes = select(func.count()).where(AuditLog.action == "schedule_changed")
    assert await db.scalar(changes) == 1


async def test_exceptions_are_added_listed_and_removed(client, db, secretary):
    today = date.today()
    shabbat = {
        "date_from": str(today + timedelta(days=1)),
        "date_to": str(today + timedelta(days=2)),
        "time_from": "16:00",
        "time_to": "19:30",
        "mode": "closed",
        "note": "שבת",
    }
    created = await client.post(f"{API}/bot/exceptions", json=shabbat)
    assert created.status_code == 201
    old = {
        **shabbat,
        "date_from": "2020-01-01",
        "date_to": "2020-01-01",
        "time_from": None,
        "time_to": None,
    }
    assert (await client.post(f"{API}/bot/exceptions", json=old)).status_code == 201
    listed = (await client.get(f"{API}/bot/exceptions")).json()
    assert [e["note"] for e in listed] == ["שבת"]

    same_day = {**shabbat, "date_to": shabbat["date_from"], "time_to": "10:00"}
    assert (await client.post(f"{API}/bot/exceptions", json=same_day)).status_code == 422
    backwards = {**shabbat, "date_to": str(today)}
    assert (await client.post(f"{API}/bot/exceptions", json=backwards)).status_code == 422

    exception_id = created.json()["id"]
    assert (await client.delete(f"{API}/bot/exceptions/{exception_id}")).status_code == 204
    assert (await client.get(f"{API}/bot/exceptions")).json() == []
    assert (await client.delete(f"{API}/bot/exceptions/{exception_id}")).status_code == 404


async def test_a_closed_exception_now_silences_the_bot(client, db, secretary):
    today = date.today()
    body = {
        "date_from": str(today - timedelta(days=1)),
        "date_to": str(today + timedelta(days=1)),
        "mode": "closed",
    }
    await client.post(f"{API}/bot/exceptions", json=body)
    status = (await client.get(f"{API}/bot/status")).json()
    assert (status["mode"], status["active"]) == ("closed", False)


# --- The owner's settings ---


async def test_alert_addresses_and_summary_time(client, owner, monkeypatch):
    monkeypatch.setattr(get_settings().alerts, "admin_email", "default@example.com")
    path = f"{API}/bot/settings"
    body = {"alert_email": "secretary@example.com", "daily_summary_time": "07:45"}
    saved = (await client.put(path, json=body)).json()
    assert saved == {
        "alert_email": "secretary@example.com",
        "admin_email": "default@example.com",
        "daily_summary_time": "07:45",
    }
    assert (await client.put(path, json={"alert_email": "not an address"})).status_code == 422
    assert (await client.put(path, json={"daily_summary_time": "25:00"})).status_code == 422
    # An empty address returns to the default.
    assert (await client.put(path, json={"alert_email": ""})).json()["alert_email"] == ""


async def test_the_owner_takes_a_record_off_the_air(client, db, owner):
    record = KnowledgeDocument(
        title="שעות", content="א-ה", category="hours", status=KnowledgeStatus.PUBLISHED
    )
    db.add(record)
    await db.commit()
    listed = (await client.get(f"{API}/knowledge")).json()
    assert [(r["title"], r["in_use"]) for r in listed] == [("שעות", True)]

    hidden = await client.put(f"{API}/knowledge/{record.id}/hidden", json={"hidden": True})
    assert (hidden.json()["hidden"], hidden.json()["in_use"]) == (True, False)
    assert await load_knowledge(db) == []
    shown = await client.put(f"{API}/knowledge/{record.id}/hidden", json={"hidden": False})
    assert shown.json()["in_use"] is True


async def test_the_owner_sees_the_month_cost(client, owner):
    cost = (await client.get(f"{API}/costs")).json()
    assert float(cost["month_cost"]) == 0
    assert float(cost["monthly_cap"]) == float(get_settings().llm.monthly_cost_cap)


async def test_labels_for_the_interface(client, secretary):
    labels = (await client.get(f"{API}/labels")).json()
    assert labels["types"]["purchase"] == "רכישת פאה"
    assert "color" in labels["fields"]
