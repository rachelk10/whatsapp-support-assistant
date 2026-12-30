import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.cli import CommandError, create_user, set_role
from app.config import get_settings
from app.main import create_app
from app.models import Conversation, Customer, Inquiry, Message
from app.models.enums import (
    DeliveryStatus,
    InquiryPriority,
    InquirySource,
    InquiryStatus,
    InquiryType,
    MessageDirection,
    MessageType,
    SenderRole,
    UserRole,
)

PASSWORD = "correct horse battery"
DEMO = "/api/v1/demo"


@pytest.fixture(autouse=True)
def skip_mfa(monkeypatch):
    monkeypatch.setattr(get_settings().auth, "skip_mfa", True)


async def log_in(client, db, email: str, role: UserRole) -> None:
    await create_user(db, email, email.split("@")[0], role, PASSWORD)
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 204


async def current_customer(db) -> Customer:
    return await db.scalar(select(Customer).order_by(Customer.id.desc()).limit(1))


async def add_bot_message(db, customer: Customer, text: str, status: DeliveryStatus) -> None:
    conversation = await db.scalar(
        select(Conversation).where(Conversation.customer_id == customer.id)
    )
    db.add(
        Message(
            conversation_id=conversation.id,
            direction=MessageDirection.OUTBOUND,
            sender_role=SenderRole.BOT,
            type=MessageType.TEXT,
            text=text,
            delivery_status=status,
            extra={"intent": "debug details"},
        )
    )
    await db.commit()


async def add_inquiry(db, customer: Customer) -> Inquiry:
    inquiry = Inquiry(
        customer_id=customer.id,
        type=InquiryType.COMPLAINT,
        status=InquiryStatus.NEW,
        priority=InquiryPriority.URGENT,
        source=InquirySource.BOT,
        details={"fields": {"what_happened": "הפאה הגיעה פגומה"}},
    )
    db.add(inquiry)
    await db.commit()
    return inquiry


async def test_she_writes_and_sees_only_what_a_customer_sees(client, db):
    await log_in(client, db, "rivka@example.com", UserRole.DEMO)
    empty = (await client.get(f"{DEMO}/chat")).json()
    assert (empty["messages"], empty["inquiries"], empty["bot_typing"]) == ([], [], False)
    assert empty["bot_mode"] == "active"

    sent = await client.post(f"{DEMO}/messages", json={"text": "שלום", "client_message_id": "a1"})
    assert sent.status_code == 202
    await client.post(f"{DEMO}/messages", json={"text": "שלום", "client_message_id": "a1"})
    chat = (await client.get(f"{DEMO}/chat")).json()
    assert [(m["sender_role"], m["text"]) for m in chat["messages"]] == [("customer", "שלום")]
    assert chat["bot_typing"] is True
    assert set(chat["messages"][0]) == {"id", "sender_role", "text", "created_at"}

    customer = await current_customer(db)
    assert customer.display_name is None
    await add_bot_message(db, customer, "היי, איך אפשר לעזור?", DeliveryStatus.SENT)
    await add_bot_message(db, customer, "תשובה שבוטלה", DeliveryStatus.CANCELLED)
    chat = (await client.get(f"{DEMO}/chat")).json()
    assert [m["text"] for m in chat["messages"]] == ["שלום", "היי, איך אפשר לעזור?"]


async def test_a_new_conversation_is_a_new_customer(client, db):
    await log_in(client, db, "rivka@example.com", UserRole.DEMO)
    await client.post(f"{DEMO}/messages", json={"text": "שלום"})
    first = await current_customer(db)
    await add_inquiry(db, first)
    assert len((await client.get(f"{DEMO}/chat")).json()["inquiries"]) == 1

    assert (await client.post(f"{DEMO}/new-conversation")).status_code == 204
    chat = (await client.get(f"{DEMO}/chat")).json()
    assert (chat["messages"], chat["inquiries"]) == ([], [])
    await client.post(f"{DEMO}/messages", json={"text": "שוב"})
    assert (await current_customer(db)).id != first.id


async def test_she_sees_her_inquiry_as_the_secretary_does_and_no_one_elses(client, db):
    await log_in(client, db, "rivka@example.com", UserRole.DEMO)
    await client.post(f"{DEMO}/messages", json={"text": "יש לי תלונה"})
    inquiry = await add_inquiry(db, await current_customer(db))

    chat = (await client.get(f"{DEMO}/chat")).json()
    assert chat["inquiries"][0]["id"] == inquiry.id
    assert chat["inquiries"][0]["priority"] == "urgent"
    details = (await client.get(f"{DEMO}/inquiries/{inquiry.id}")).json()
    assert details["fields"] == {"what_happened": "הפאה הגיעה פגומה"}
    assert details["type"] == "complaint"

    # A customer of the test chat, or of another demo user, is not hers.
    other = Customer(external_channel="test_chat", external_id="someone-else", profile_name="x")
    db.add(other)
    await db.commit()
    foreign = await add_inquiry(db, other)
    assert (await client.get(f"{DEMO}/inquiries/{foreign.id}")).status_code == 404
    assert (await client.get(f"{DEMO}/inquiries/999999")).status_code == 404


async def test_two_demo_users_do_not_see_each_other(client, db):
    await log_in(client, db, "rivka@example.com", UserRole.DEMO)
    await client.post(f"{DEMO}/messages", json={"text": "של רבקה"})
    inquiry = await add_inquiry(db, await current_customer(db))
    await client.post("/api/v1/auth/logout")

    await log_in(client, db, "sara@example.com", UserRole.DEMO)
    assert (await client.get(f"{DEMO}/chat")).json()["messages"] == []
    assert (await client.get(f"{DEMO}/inquiries/{inquiry.id}")).status_code == 404


async def test_the_owner_can_open_the_demo_too(client, db):
    await log_in(client, db, "owner@example.com", UserRole.OWNER)
    assert (await client.get(f"{DEMO}/chat")).status_code == 200


async def test_the_demo_user_reaches_nothing_else(client, db):
    await log_in(client, db, "rivka@example.com", UserRole.DEMO)
    for path in ("/inquiries", "/conversations/waiting", "/bot/status", "/bot/settings", "/labels"):
        assert (await client.get(f"/api/v1{path}")).status_code == 403, path
    assert (await client.get("/api/v1/test-chat/customers")).status_code == 403
    assert (await client.get(f"{DEMO}/labels")).status_code == 200


async def test_the_secretary_cannot_use_the_demo(client, db):
    await log_in(client, db, "secretary@example.com", UserRole.SECRETARY)
    assert (await client.get(f"{DEMO}/chat")).status_code == 403


async def test_no_demo_in_production(monkeypatch, db):
    await create_user(db, "rivka@example.com", "רבקה", UserRole.DEMO, PASSWORD)
    monkeypatch.setattr(get_settings(), "environment", "prod")
    app = create_app()
    assert not any(getattr(route, "path", "").startswith(DEMO) for route in app.routes)
    async with AsyncClient(transport=ASGITransport(app), base_url="https://test") as http:
        login = await http.post(
            "/api/v1/auth/login", json={"email": "rivka@example.com", "password": PASSWORD}
        )
        assert login.status_code == 400
    with pytest.raises(CommandError):
        await create_user(db, "sara@example.com", "שרה", UserRole.DEMO, PASSWORD)
    with pytest.raises(CommandError):
        await set_role(db, "rivka@example.com", UserRole.DEMO)
