"""Structured output of the two model calls. Validated by Pydantic before use."""

from enum import StrEnum

from pydantic import BaseModel, Field


class Intent(StrEnum):
    PURCHASE = "purchase"
    UPGRADE_OR_RECOLOR = "upgrade_or_recolor"
    STYLING = "styling"
    GENERAL_QUESTION = "general_question"
    PRICE_QUESTION = "price_question"
    ORDER_STATUS = "order_status"
    APPOINTMENT_CHANGE = "appointment_change"
    APPOINTMENT_CANCEL = "appointment_cancel"
    COMPLAINT = "complaint"
    REFUND_OR_WARRANTY = "refund_or_warranty"
    REQUEST_HUMAN = "request_human"
    CORRECTION = "correction"
    CANCEL_REQUEST = "cancel_request"
    GREETING_OR_OFFTOPIC = "greeting_or_offtopic"
    UNCLEAR = "unclear"


class Language(StrEnum):
    HEBREW = "he"
    ENGLISH = "en"
    OTHER = "other"


class Urgency(StrEnum):
    NORMAL = "normal"
    URGENT = "urgent"


class Sentiment(StrEnum):
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    ANGRY = "angry"


# No defaults: the provider's strict structured output requires every field.
class Analysis(BaseModel):
    intent: Intent
    secondary_intents: list[Intent]
    confidence: float = Field(ge=0, le=1)
    customer_requests_human: bool
    urgency: Urgency
    sentiment: Sentiment
    sensitive_content: bool
    language: Language


class Answer(BaseModel):
    found_in_knowledge: bool
    knowledge_ids: list[int]
    text: str
