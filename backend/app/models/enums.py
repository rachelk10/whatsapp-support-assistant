"""Enum values stored in the database. Hebrew labels belong to the UI."""

from enum import StrEnum


class UserRole(StrEnum):
    SECRETARY = "secretary"
    OWNER = "owner"
    # Only plays with the bot in the demo screen. Never allowed in production.
    DEMO = "demo"


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"


class MessageDirection(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class SenderRole(StrEnum):
    CUSTOMER = "customer"
    BOT = "bot"
    SECRETARY = "secretary"
    SYSTEM = "system"


class MessageType(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENT = "document"
    STICKER = "sticker"
    LOCATION = "location"
    SYSTEM = "system"
    BUTTON_REPLY = "button_reply"


class ProcessingStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"


class DeliveryStatus(StrEnum):
    QUEUED = "queued"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class InquiryType(StrEnum):
    PURCHASE = "purchase"
    UPGRADE = "upgrade"
    STYLING = "styling"
    GENERAL_QUESTION = "general_question"
    PRICE_QUESTION = "price_question"
    ORDER_STATUS = "order_status"
    APPOINTMENT_CHANGE = "appointment_change"
    APPOINTMENT_CANCEL = "appointment_cancel"
    COMPLAINT = "complaint"
    REFUND_WARRANTY = "refund_warranty"
    HANDOFF_REQUEST = "handoff_request"
    OTHER = "other"


class InquiryStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    WAITING_CUSTOMER = "waiting_customer"
    DONE = "done"
    CANCELLED_BY_CUSTOMER = "cancelled_by_customer"
    CLOSED_NO_RESPONSE = "closed_no_response"


class InquiryPriority(StrEnum):
    NORMAL = "normal"
    URGENT = "urgent"


class InquirySource(StrEnum):
    BOT = "bot"
    SECRETARY = "secretary"
    SYSTEM = "system"


class PartialReason(StrEnum):
    IDLE_TIMEOUT = "idle_timeout"
    TOPIC_SWITCH = "topic_switch"


class HandoffReason(StrEnum):
    COMPLAINT = "complaint"
    REFUND_WARRANTY = "refund_warranty"
    HUMAN_REQUESTED = "human_requested"
    VALIDATION_FAILED = "validation_failed"
    LLM_FAILED = "llm_failed"
    UNCLEAR_X3 = "unclear_x3"
    ORDER_STATUS = "order_status"
    APPOINTMENT_CHANGE = "appointment_change"
    OUT_OF_SCOPE = "out_of_scope"
    # The customer pressed for a price that is not in the knowledge base.
    PRICE_PRESSURE = "price_pressure"


class KnowledgeStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"


class ScheduleExceptionMode(StrEnum):
    CLOSED = "closed"
    SECRETARY_OFF = "secretary_off"


class MistakeCategory(StrEnum):
    WRONG_INFO = "wrong_info"
    TONE = "tone"
    MISSED_HANDOFF = "missed_handoff"
    UNNEEDED_HANDOFF = "unneeded_handoff"
    WRONG_FIELD = "wrong_field"
    OTHER = "other"


class NotificationKind(StrEnum):
    URGENT_INQUIRY = "urgent_inquiry"
    DAILY_SUMMARY = "daily_summary"
    FAILURE = "failure"


class NotificationStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"
