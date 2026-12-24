"""What the server does with an analyzed message. The model never decides this."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.models.enums import HandoffReason, InquiryPriority, InquiryType
from app.pipeline.schemas import Analysis, Intent, Language
from app.templates import TemplateKey

if TYPE_CHECKING:
    from app.pipeline.workflow import Decision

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
# Intents that become an inquiry for the secretary. The collection flows are in workflow.py;
# the complaint handling of stage 4 replaces its entries here.
HANDOFFS: dict[Intent, HandoffPlan] = {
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
}
# A correction or a cancellation with no request in the conversation to apply it to.
OUTSIDE_A_FLOW: dict[Intent, HandoffPlan] = {
    Intent.CORRECTION: HandoffPlan(InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE, N),
    Intent.CANCEL_REQUEST: HandoffPlan(InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE, N),
}
OTHER_LANGUAGE = HandoffPlan(InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE, N)
FLOW_TYPES = {
    Intent.PURCHASE: InquiryType.PURCHASE,
    Intent.UPGRADE_OR_RECOLOR: InquiryType.UPGRADE,
    Intent.STYLING: InquiryType.STYLING,
}


def inquiry_type_for(intent: Intent | None) -> InquiryType:
    if intent == Intent.PRICE_QUESTION:
        return InquiryType.PRICE_QUESTION
    if intent in ANSWERED:
        return InquiryType.GENERAL_QUESTION
    if intent in FLOW_TYPES:
        return FLOW_TYPES[intent]
    if intent in HANDOFFS:
        return HANDOFFS[intent].type
    return InquiryType.OTHER


def handoff_for(analysis: Analysis, *, in_flow: bool) -> HandoffPlan | None:
    """None when the bot goes on; otherwise the inquiry to hand to the secretary."""
    if analysis.language == Language.OTHER:
        return OTHER_LANGUAGE
    if analysis.customer_requests_human:
        return HANDOFFS[Intent.REQUEST_HUMAN]
    if not in_flow and analysis.intent in OUTSIDE_A_FLOW:
        return OUTSIDE_A_FLOW[analysis.intent]
    return HANDOFFS.get(analysis.intent)


def unclear_plan() -> HandoffPlan:
    """Repeated misunderstandings: the secretary takes over."""
    return HandoffPlan(InquiryType.OTHER, HandoffReason.UNCLEAR_X3, U)


@dataclass
class OutgoingText:
    text: str
    template: TemplateKey | None = None
    # Placeholders of the template, such as {summary}.
    values: dict[str, str] = field(default_factory=dict)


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
    # The collection state and the collection inquiries to write. None: state unchanged.
    workflow: "Decision | None" = None
    # A request is waiting for the secretary (a collection inquiry was completed).
    awaiting_human: bool = False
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
