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
    # Her reply to after_hours_check: she already got an answer.
    ALREADY_ANSWERED = "already_answered"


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


class Confirmation(StrEnum):
    YES = "yes"
    NO = "no"


# Normalized field values (Appendix A of the specification). A value that is not on a list
# is "other", and the customer's own words are kept in the matching text field.
class Color(StrEnum):
    BLACK = "black"
    DARK_BROWN = "dark_brown"
    BROWN = "brown"
    LIGHT_BROWN = "light_brown"
    BLONDE = "blonde"
    RED = "red"
    GRAY = "gray"
    HIGHLIGHTS = "highlights"
    CUSTOM = "custom"
    PER_IMAGE = "per_image"
    UNKNOWN = "unknown"


class Length(StrEnum):
    SHORT = "short"
    CHIN = "chin"
    SHOULDER = "shoulder"
    MID_BACK = "mid_back"
    LONG = "long"
    CUSTOM = "custom"


class HairType(StrEnum):
    NATURAL = "natural"
    SYNTHETIC = "synthetic"
    MIXED = "mixed"
    UNKNOWN = "unknown"
    CONSULT = "consult"


class UpgradeType(StrEnum):
    RECOLOR = "recolor"
    CUT = "cut"
    RESTYLE = "restyle"
    REPAIR = "repair"
    WASH = "wash"
    OTHER = "other"


class StylingService(StrEnum):
    WASH_AND_STYLE = "wash_and_style"
    STYLE_ONLY = "style_only"
    EVENT_STYLING = "event_styling"
    OTHER = "other"


# No defaults: the provider's strict structured output requires every field.
class Extracted(BaseModel):
    """Details given in the latest customer messages. null when not given."""

    color: Color | None
    color_raw: str | None
    length: Length | None
    length_cm: int | None
    model_or_image: str | None
    preferences: str | None
    upgrade_type: UpgradeType | None
    wig_details: str | None
    request_description: str | None
    preferred_time: str | None
    styling_service: StylingService | None
    requested_time: str | None
    additional_details: str | None
    # A complaint or a refund request.
    issue_description: str | None
    issue_time: str | None
    order_reference: str | None


class Analysis(BaseModel):
    intent: Intent
    secondary_intents: list[Intent]
    confidence: float = Field(ge=0, le=1)
    customer_requests_human: bool
    urgency: Urgency
    sentiment: Sentiment
    sensitive_content: bool
    language: Language
    extracted: Extracted
    # The writer's own name, never the name of the person she writes for.
    customer_name: str | None
    # Who the request is for, when she writes for someone else (a gift, a relative).
    contact_for: str | None
    # She asks for another, separate item of the same kind (for example a second wig).
    separate_request: bool
    # Her answer when the bot's last message was a yes or no question.
    confirmation: Confirmation | None


class Answer(BaseModel):
    found_in_knowledge: bool
    knowledge_ids: list[int]
    text: str


class InquirySummary(BaseModel):
    """The model's summary of an inquiry for the secretary."""

    text: str
