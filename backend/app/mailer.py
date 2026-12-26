"""Email Adapter: generic SMTP, with the connection details in environment variables.

Business code calls get_email_sender() and never knows which server is behind it. In
development it is Mailpit, which keeps every email and sends none out.
"""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from app.config import SMTPSettings, get_settings


class EmailNotConfigured(Exception):
    pass


class EmailSender(Protocol):
    async def send(self, to: str, subject: str, body: str) -> None: ...


def build_message(sender: str, to: str, subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    # A line break in a value must not add a header.
    message["Subject"] = " ".join(subject.split())
    message.set_content(body, charset="utf-8")
    return message


class SMTPSender:
    def __init__(self, settings: SMTPSettings) -> None:
        self.settings = settings

    async def send(self, to: str, subject: str, body: str) -> None:
        message = build_message(self.settings.from_address, to, subject, body)
        await asyncio.to_thread(self._send, message)

    def _send(self, message: EmailMessage) -> None:
        s = self.settings
        assert s.host is not None
        context = ssl.create_default_context()
        if s.security == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(
                s.host, s.port, timeout=s.timeout_seconds, context=context
            )
        else:
            client = smtplib.SMTP(s.host, s.port, timeout=s.timeout_seconds)
        with client:
            if s.security == "starttls":
                client.starttls(context=context)
            if s.username and s.password:
                client.login(s.username, s.password.get_secret_value())
            client.send_message(message)


class UnconfiguredSender:
    async def send(self, to: str, subject: str, body: str) -> None:
        raise EmailNotConfigured("SMTP__HOST is not set")


def get_email_sender() -> EmailSender:
    settings = get_settings().smtp
    if not settings.host:
        return UnconfiguredSender()
    return SMTPSender(settings)
