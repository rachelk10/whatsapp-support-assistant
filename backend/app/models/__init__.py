"""All models. Importing this package registers every table on Base.metadata."""

from app.models.conversations import Attachment, Conversation, Customer, Message
from app.models.inquiries import BotMistakeReport, Inquiry, InquiryNote
from app.models.notifications import Notification
from app.models.settings import (
    BotSetting,
    KnowledgeDocument,
    LLMCallLog,
    MessageTemplate,
    ScheduleException,
    WorkHours,
)
from app.models.users import AuditLog, AuthSession, User

__all__ = [
    "Attachment",
    "AuditLog",
    "AuthSession",
    "BotMistakeReport",
    "BotSetting",
    "Conversation",
    "Customer",
    "Inquiry",
    "InquiryNote",
    "KnowledgeDocument",
    "LLMCallLog",
    "Message",
    "MessageTemplate",
    "Notification",
    "ScheduleException",
    "User",
    "WorkHours",
]
