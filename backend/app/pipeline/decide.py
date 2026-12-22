"""What the server does with an analyzed message. The model never decides this."""

from dataclasses import dataclass, field
from typing import Any

from app.models.enums import HandoffReason, InquiryPriority, InquiryType
from app.pipeline.schemas import Analysis, Intent, Language
from app.templates import TemplateKey

# Answered from the knowledge base, without a handoff.
ANSWERED = {
    Intent.GENERAL_QUESTION,
    Intent.PRICE_QUESTION,
    Intent.GREETING_OR_OFFTOPIC,
    Intent.UNCLEAR,
}
# An answer to these must rely on at least one knowledge record.
NEEDS_KNOWLEDGE = {Intent.GENERAL_QUESTION, Intent.PRICE_QUESTION}


@dataclass(frozen=True)
class HandoffPlan:
    type: InquiryType
    reason: HandoffReason | None
    priority: InquiryPriority


N, U = InquiryPriority.NORMAL, InquiryPriority.URGENT
# Stage 2: every intent that is not answered becomes an inquiry for the secretary. The
# collection flows (stage 3) and the complaint handling (stage 4) replace these entries.
HANDOFFS: dict[Intent, HandoffPlan] = {
    Intent.PURCHASE: HandoffPlan(InquiryType.PURCHASE, None, N),
    Intent.UPGRADE_OR_RECOLOR: HandoffPlan(InquiryType.UPGRADE, None, N),
    Intent.STYLING: HandoffPlan(InquiryType.STYLING, None, N),
    Intent.ORDER_STATUS: HandoffPlan(InquiryType.ORDER_STATUS, HandoffReason.ORDER_STATUS, N),
    Intent.APPOINTMENT_CHANGE: HandoffPlan(
        InquiryType.APPOINTMENT_CHANGE, HandoffReason.APPOINTMENT_CHANGE, N
    ),
    Intent.APPOINTMENT_CANCEL: HandoffPlan(
        InquiryType.APPOINTMENT_CANCEL, HandoffReason.APPOINTMENT_CHANGE, N
    ),
    Intent.COMPLAINT: HandoffPlan(InquiryType.COMPLAINT, HandoffReason.COMPLAINT, U),
    Intent.REFUND_OR_WARRANTY: HandoffPlan(
        InquiryType.REFUND_WARRANTY, HandoffReason.REFUND_WARRANTY, U
    ),
    Intent.REQUEST_HUMAN: HandoffPlan(
        InquiryType.HANDOFF_REQUEST, HandoffReason.HUMAN_REQUESTED, U
    ),
    Intent.CORRECTION: HandoffPlan(InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE, N),
    Intent.CANCEL_REQUEST: HandoffPlan(InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE, N),
}
OTHER_LANGUAGE = HandoffPlan(InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE, N)


def inquiry_type_for(intent: Intent | None) -> InquiryType:
    if intent == Intent.PRICE_QUESTION:
        return InquiryType.PRICE_QUESTION
    if intent in ANSWERED:
        return InquiryType.GENERAL_QUESTION
    if intent in HANDOFFS:
        return HANDOFFS[intent].type
    return InquiryType.OTHER


def handoff_for(analysis: Analysis) -> HandoffPlan | None:
    """None when the bot answers; otherwise the inquiry to hand to the secretary."""
    if analysis.language == Language.OTHER:
        return OTHER_LANGUAGE
    if analysis.customer_requests_human:
        return HANDOFFS[Intent.REQUEST_HUMAN]
    return HANDOFFS.get(analysis.intent)


@dataclass
class OutgoingText:
    text: str
    template: TemplateKey | None = None


@dataclass
class InquiryPlan:
    type: InquiryType
    priority: InquiryPriority
    reason: HandoffReason | None


@dataclass
class Outcome:
    """Everything one processing round writes, in a single transaction."""

    messages: list[OutgoingText]
    inquiry: InquiryPlan | None = None
    # Turn on human_handling: the bot leaves the conversation to the secretary.
    handoff: bool = False
    # For the test chat: analysis, checks, prompt versions. Stored on the bot message.
    debug: dict[str, Any] = field(default_factory=dict)


def template_outcome(
    template: TemplateKey,
    inquiry_type: InquiryType,
    priority: InquiryPriority,
    reason: HandoffReason | None,
    *,
    handoff: bool,
    debug: dict[str, Any],
) -> Outcome:
    return Outcome(
        messages=[OutgoingText("", template)],
        inquiry=InquiryPlan(inquiry_type, priority, reason),
        handoff=handoff,
        debug=debug,
    )
