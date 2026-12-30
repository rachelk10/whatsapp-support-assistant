import pytest
from httpx import ASGITransport, AsyncClient

from app.cli import create_user
from app.config import get_settings
from app.main import create_app
from app.models.enums import UserRole

PASSWORD = "correct horse battery"
CHAT = "/api/v1/test-chat"


@pytest.fixture(autouse=True)
def skip_mfa(monkeypatch):
    monkeypatch.setattr(get_settings().auth, "skip_mfa", True)


async def log_in_as(client, db, role: UserRole) -> None:
    email = f"{role.value}@example.com"
    await create_user(db, email, role.value, role, PASSWORD)
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 204


async def test_owner_talks_to_the_bot_and_acts_as_the_secretary(client, db):
    await log_in_as(client, db, UserRole.OWNER)
    customer = (await client.post(f"{CHAT}/customers", json={"name": "דנה"})).json()
    path = f"{CHAT}/customers/{customer['id']}"
    assert (await client.get(f"{CHAT}/customers")).json() == [customer]
    assert (await client.get(path)).json()["bot_typing"] is False

    sent = await client.post(f"{path}/messages", json={"text": "שלום", "client_message_id": "x1"})
    assert sent.json() == {"duplicate": False}
    again = await client.post(f"{path}/messages", json={"text": "שלום", "client_message_id": "x1"})
    assert again.json() == {"duplicate": True}

    chat = (await client.get(path)).json()
    assert [(m["sender_role"], m["text"], m["processing_status"]) for m in chat["messages"]] == [
        ("customer", "שלום", "pending")
    ]
    # Her message waits for the bot, which is active: the chat shows that it is typing.
    assert chat["bot_typing"] is True
    assert chat["conversation"]["human_handling"] is False

    assert (
        await client.post(f"{path}/secretary-messages", json={"text": "היי"})
    ).status_code == 204
    chat = (await client.get(path)).json()
    assert chat["conversation"]["human_handling"] is True
    assert chat["messages"][-1]["sender_role"] == "secretary"

    assert (await client.post(f"{path}/return-to-bot")).status_code == 204
    assert (await client.get(path)).json()["conversation"]["human_handling"] is False
    assert (await client.post(f"{path}/handling")).status_code == 204
    assert (await client.get(path)).json()["conversation"]["human_handling"] is True

    assert (await client.post(f"{path}/reset")).status_code == 204
    assert (await client.get(path)).json()["conversation"]["status"] == "closed"
    await client.post(f"{path}/messages", json={"text": "שוב שלום"})
    chat = (await client.get(path)).json()
    assert chat["conversation"]["status"] == "active"
    assert [m["text"] for m in chat["messages"]] == ["שוב שלום"]


async def test_the_secretary_role_cannot_use_the_test_chat(client, db):
    await log_in_as(client, db, UserRole.SECRETARY)
    assert (await client.get(f"{CHAT}/customers")).status_code == 403


async def test_logged_out_users_cannot_use_the_test_chat(client):
    assert (await client.get(f"{CHAT}/customers")).status_code == 401


async def test_the_test_chat_does_not_exist_in_production(monkeypatch):
    monkeypatch.setattr(get_settings(), "environment", "prod")
    monkeypatch.setattr(get_settings().auth, "skip_mfa", False)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app), base_url="https://test") as http:
        assert (await http.get(f"{CHAT}/customers")).status_code == 404
        assert (await http.post(f"{CHAT}/customers", json={"name": "x"})).status_code == 404
    assert not any(getattr(route, "path", "").startswith(CHAT) for route in app.routes)


async def test_mock_time_for_bot_hours(client, db):
    await log_in_as(client, db, UserRole.OWNER)
    assert (await client.get(f"{CHAT}/clock")).json()["mocked"] is False
    # Sunday 10:00 with no work hours set: the bot is active.
    clock = (await client.put(f"{CHAT}/clock", json={"now": "2027-01-03T10:00:00"})).json()
    assert clock["mocked"] is True
    assert clock["now"].startswith("2027-01-03T10:00")
    assert (clock["bot_mode"], clock["reason"]) == ("active", "outside_work_hours")
    assert (await client.put(f"{CHAT}/clock", json={"now": None})).json()["mocked"] is False


async def test_only_the_owner_moves_the_clock(client, db):
    await log_in_as(client, db, UserRole.SECRETARY)
    assert (await client.put(f"{CHAT}/clock", json={"now": None})).status_code == 403
