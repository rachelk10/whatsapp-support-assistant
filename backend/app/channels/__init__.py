"""Channel adapters: convert channel messages to the internal format and send outgoing ones."""

from typing import Protocol

from app.models import Customer, Message


class ChannelAdapter(Protocol):
    name: str

    async def send(self, customer: Customer, message: Message) -> str:
        """Deliver the message and return the channel's id for it. Raise on failure."""
        ...


def get_adapter(channel: str | None) -> ChannelAdapter:
    from app.channels.test_chat import TestChatAdapter

    adapters: dict[str, ChannelAdapter] = {TestChatAdapter.name: TestChatAdapter()}
    adapter = adapters.get(channel or "")
    if adapter is None:
        raise LookupError(f"no adapter for channel {channel!r}")
    return adapter
