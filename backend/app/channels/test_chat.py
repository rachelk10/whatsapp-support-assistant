"""The test chat channel. Its customers read the conversation from the database, so sending
only marks the message as delivered."""

from app.models import Customer, Message

CHANNEL = "test_chat"


class TestChatAdapter:
    __test__ = False  # not a pytest class
    name = CHANNEL

    async def send(self, customer: Customer, message: Message) -> str:
        return f"{CHANNEL}:out:{message.id}"
