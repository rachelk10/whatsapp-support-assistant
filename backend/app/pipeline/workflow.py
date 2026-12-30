"""The Workflow: the state machine of the three collection flows.

Pure functions of the conversation state, the analysis of the latest messages and facts
loaded from the database. The server, not the model, decides which detail to ask next and
when an inquiry is created, updated or saved as partial. Nothing here touches the database.
"""

import copy
import dataclasses
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.config import WorkflowSettings
from app.models.enums import InquiryType, PartialReason
from app.pipeline.decide import HandoffPlan, handoff_for, unclear_plan
from app.pipeline.schemas import Analysis, Confirmation, Intent


class Flow(StrEnum):
    PURCHASE = "purchase"
    UPGRADE = "upgrade"
    STYLING = "styling"


FLOW_OF_INTENT = {
    Intent.PURCHASE: Flow.PURCHASE,
    Intent.UPGRADE_OR_RECOLOR: Flow.UPGRADE,
    Intent.STYLING: Flow.STYLING,
}
INQUIRY_TYPE = {
    Flow.PURCHASE: InquiryType.PURCHASE,
    Flow.UPGRADE: InquiryType.UPGRADE,
    Flow.STYLING: InquiryType.STYLING,
}
FLOW_OF_TYPE = {value: key for key, value in INQUIRY_TYPE.items()}

NAME = "name"
CONTACT_FOR = "contact_for"
# The one general request for details, in the flows of WorkflowSettings.general_ask_flows.
GENERAL = "details"
# Asked, in this order. The name comes last, and only when it is needed.
ASKED: dict[Flow, tuple[str, ...]] = {
    # Hair type is not asked: the business works with natural hair only.
    Flow.PURCHASE: ("color", "length"),
    Flow.UPGRADE: ("upgrade_type", "wig_details", "request_description"),
    Flow.STYLING: ("styling_service", "requested_time"),
}
# Kept when given, never asked.
CAPTURED: dict[Flow, tuple[str, ...]] = {
    Flow.PURCHASE: ("color_raw", "length_cm", "model_or_image", "preferences"),
    Flow.UPGRADE: ("preferred_time",),
    Flow.STYLING: ("additional_details",),
}
# Questions answered in the middle of a collection without leaving it.
SIDE_INTENTS = {Intent.GENERAL_QUESTION, Intent.PRICE_QUESTION, Intent.GREETING_OR_OFFTOPIC}
QUESTION_INTENTS = {Intent.GENERAL_QUESTION, Intent.PRICE_QUESTION}

# For the prompts. The Hebrew names the customer sees are in config/labels.toml.
FLOW_DESCRIPTIONS = {
    Flow.PURCHASE: "buying a new wig",
    Flow.UPGRADE: "upgrading or recoloring a wig she has",
    Flow.STYLING: "styling a wig",
}
FIELD_HINTS = {
    "color": "the color she wants",
    "length": "the length she wants",
    "upgrade_type": "what she wants done: recolor, cut, restyle, repair or wash",
    "wig_details": "details of her wig, such as its color, length or age",
    "request_description": "a short description of what she would like",
    "styling_service": "which service: wash and style, style only, or styling for an event",
    "requested_time": "when she would like the styling",
    NAME: "her name, so that the secretary knows whom to get back to",
    GENERAL: (
        "one short, general invitation to write what she needs and any detail about her wig "
        "that could help understand her request, in the spirit of: בינתיים, אשמח שתכתבי לי מה "
        "את צריכה, וכל פרט על הפאה שיכול לעזור לנו להבין. Fit it to her request; do not list "
        "or ask about specific details"
    ),
}

STEP_CONFIRM_SAME = "confirm_same_request"
STEP_CONFIRM_SEPARATE = "confirm_separate_request"
STEP_RECORDED = "recorded"


def flow_fields(flow: Flow) -> tuple[str, ...]:
    return (NAME, CONTACT_FOR, *ASKED[flow], *CAPTURED[flow])


@dataclass
class FlowState:
    """The collection state of a conversation, stored in its columns."""

    flow: Flow | None = None
    # The detail asked last, a confirmation question, or "recorded".
    step: str | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    # How many times each detail was asked.
    asked: dict[str, int] = field(default_factory=dict)
    ask_name: bool = False
    # The inquiry this collection writes to, once it exists (partial or complete).
    inquiry_id: int | None = None
    # An open inquiry of the same type, while the bot asks whether it is the same request.
    candidate_id: int | None = None
    # Details given with a request for another item, until she confirms it is separate,
    # and the step the confirmation question interrupted.
    pending: dict[str, Any] = field(default_factory=dict)
    resume_step: str | None = None
    # Questions passed to the secretary during the collection (price_question, ...).
    open_questions: list[str] = field(default_factory=list)
    # Consecutive unclear messages.
    unclear: int = 0
    # Consecutive price questions; the answer step resets it when it gives an approved price.
    price_asks: int = 0
    # A related detail asked in the same question as step, if any.
    also: list[str] = field(default_factory=list)

    def order(self) -> list[str]:
        if self.flow is None:
            return []
        return [*ASKED[self.flow], *([NAME] if self.ask_name else [])]

    def asking(self) -> list[str]:
        """The details the bot's last question asked about."""
        if self.step == GENERAL:
            return [self.step, *self.also]
        if self.step is None or self.step not in self.order():
            return []
        return [self.step, *self.also]

    def missing(self) -> list[str]:
        return [name for name in self.order() if name not in self.fields]

    def has_details(self) -> bool:
        """At least one detail of the request itself, not only who it is for."""
        return any(name not in (NAME, CONTACT_FOR) for name in self.fields)


@dataclass(frozen=True)
class KnownInquiry:
    """An open collection inquiry of the customer."""

    id: int
    flow: Flow
    same_conversation: bool
    is_complete: bool
    fields: dict[str, Any]
    asked: dict[str, int]
    ask_name: bool
    open_questions: list[str]


@dataclass(frozen=True)
class Facts:
    # A name to get back to her by: the one she gave, or her WhatsApp profile name.
    has_name: bool
    # The name was already asked in an earlier inquiry. It is asked once.
    name_asked_before: bool
    # Open inquiries of the collection types: of this conversation, or created within the
    # same-request window. Newest first. Never the conversation's current inquiry.
    open_inquiries: tuple[KnownInquiry, ...] = ()

    def find(self, inquiry_id: int | None) -> KnownInquiry | None:
        return next((i for i in self.open_inquiries if i.id == inquiry_id), None)

    def partial_here(self, flow: Flow) -> KnownInquiry | None:
        """A partial inquiry of this conversation: a return to it updates it without asking."""
        return next(
            (
                i
                for i in self.open_inquiries
                if i.flow == flow and i.same_conversation and not i.is_complete
            ),
            None,
        )

    def same_type(self, flow: Flow) -> KnownInquiry | None:
        """Another open inquiry of the same type: the bot asks whether it is the same one."""
        return next(
            (
                i
                for i in self.open_inquiries
                if i.flow == flow and not (i.same_conversation and not i.is_complete)
            ),
            None,
        )


class Action(StrEnum):
    # No collection: the regular answer from the knowledge base.
    ANSWER = "answer"
    # Ask about the details in state.asking(). The model words the question.
    ASK = "ask"
    # The inquiry was created, completed or updated. A fixed summary is sent.
    RECORD = "record"
    CONFIRM_SAME = "confirm_same"
    CONFIRM_SEPARATE = "confirm_separate"
    CANCEL = "cancel"
    HANDOFF = "handoff"


@dataclass(frozen=True)
class InquiryWrite:
    """Create (state.inquiry_id is None) or update the inquiry of a collection."""

    state: FlowState
    complete: bool
    # Set on a new partial inquiry. An existing one keeps its reason until it is complete.
    partial_reason: PartialReason | None = None
    # The written inquiry becomes the conversation's current inquiry.
    link: bool = False


@dataclass
class Decision:
    action: Action
    # The state to store when the round is written.
    state: FlowState
    writes: list[InquiryWrite] = field(default_factory=list)
    cancel_inquiry_id: int | None = None
    handoff: HandoffPlan | None = None
    # A name she gave for herself. It becomes the customer's approved name.
    customer_name: str | None = None


def decide(
    state: FlowState, analysis: Analysis, facts: Facts, settings: WorkflowSettings
) -> Decision:
    s = copy.deepcopy(state)
    d = Decision(Action.ANSWER, s, customer_name=_clean(analysis.customer_name))
    s.unclear = s.unclear + 1 if analysis.intent == Intent.UNCLEAR else 0
    s.price_asks = s.price_asks + 1 if analysis.intent == Intent.PRICE_QUESTION else 0

    plan = handoff_for(analysis, in_flow=s.flow is not None)
    if plan is None and s.unclear >= settings.max_unclear:
        plan = unclear_plan()
    if plan is not None:
        leave(d)
        d.action, d.handoff = Action.HANDOFF, plan
        return d

    if analysis.intent == Intent.CANCEL_REQUEST:
        # In a flow: cancel it. Outside one, handoff_for already handed it to the secretary.
        d.cancel_inquiry_id = s.inquiry_id
        d.state = FlowState()
        d.action = Action.CANCEL
        return d

    given = given_details(analysis, d.customer_name)
    carry: dict[str, Any] = {}
    # What the inquiry holds, when details she gave before it was loaded are not in it yet.
    baseline: dict[str, Any] | None = None
    resolved = False
    if s.step == STEP_CONFIRM_SAME:
        candidate = facts.find(s.candidate_id)
        s.candidate_id, s.step = None, None
        if analysis.confirmation == Confirmation.YES and candidate is not None:
            baseline = dict(candidate.fields)
            _load(s, candidate)
        resolved = analysis.confirmation is not None
    elif s.step == STEP_CONFIRM_SEPARATE:
        carry, s.pending = s.pending, {}
        s.step, s.resume_step = s.resume_step, None
        if analysis.confirmation == Confirmation.YES:
            # A separate request: the current one is closed as it is, and a new one starts.
            flow = s.flow
            assert flow is not None
            name_asked = leave(d)
            s = d.state
            s.flow = flow
            s.ask_name = not facts.has_name and not facts.name_asked_before and not name_asked
        resolved = analysis.confirmation is not None

    new_flow = FLOW_OF_INTENT.get(analysis.intent)
    if not resolved and new_flow is not None and new_flow != s.flow:
        # A topic switch. The previous collection is kept as a partial inquiry.
        name_asked = leave(d)
        s = d.state
        if _start(s, new_flow, facts, given, name_asked):
            d.action = Action.CONFIRM_SAME
            return d
    elif (
        not resolved
        and new_flow is not None
        and analysis.separate_request
        and (s.step == STEP_RECORDED or s.has_details())
    ):
        s.pending = _for_flow(given, new_flow)
        s.step, s.resume_step = STEP_CONFIRM_SEPARATE, s.step
        d.action = Action.CONFIRM_SEPARATE
        return d

    if s.flow is None:
        return d

    before = dict(s.fields) if baseline is None else baseline
    s.fields.update({**carry, **_for_flow(given, s.flow)})
    changed = s.fields != before
    following = _next(s, settings)
    if not following:
        if s.step == STEP_RECORDED and not changed and not resolved:
            # Nothing new about a recorded inquiry: a regular answer.
            return d
        s.step, s.also = STEP_RECORDED, []
        d.writes.append(InquiryWrite(copy.deepcopy(s), complete=True, link=True))
        d.action = Action.RECORD
        return d

    s.step, s.also = following[0], following[1:]
    if analysis.intent not in SIDE_INTENTS:
        for name in following:
            s.asked[name] = s.asked.get(name, 0) + 1
    if s.inquiry_id is not None and changed:
        d.writes.append(InquiryWrite(copy.deepcopy(s), complete=False, link=True))
    d.action = Action.ASK
    return d


def leave(d: Decision) -> bool:
    """End the current collection and reset the state.

    Details collected without an inquiry are saved as a partial inquiry (topic_switch); an
    inquiry that already exists is brought up to date. Returns whether the name was asked.
    """
    s = d.state
    # Nothing written in this round becomes the current inquiry of the reset state.
    d.writes = [dataclasses.replace(write, link=False) for write in d.writes]
    step = s.resume_step if s.step == STEP_CONFIRM_SEPARATE else s.step
    if s.flow is not None and step != STEP_RECORDED:
        if s.inquiry_id is not None:
            d.writes.append(InquiryWrite(copy.deepcopy(s), complete=False))
        elif s.has_details():
            partial = InquiryWrite(
                copy.deepcopy(s), complete=False, partial_reason=PartialReason.TOPIC_SWITCH
            )
            d.writes.append(partial)
    d.state = FlowState()
    return s.asked.get(NAME, 0) > 0


def record_question(state: FlowState, intent: Intent) -> FlowState:
    """A question the knowledge base does not answer, recorded in the collection's inquiry."""
    s = copy.deepcopy(state)
    if intent.value not in s.open_questions:
        s.open_questions.append(intent.value)
    return s


def _start(s: FlowState, flow: Flow, facts: Facts, given: dict[str, Any], name_asked: bool) -> bool:
    """Start a flow on a reset state. Returns True when the bot must ask about an open
    inquiry of the same type first."""
    s.flow = flow
    partial = facts.partial_here(flow)
    if partial is not None:
        _load(s, partial)
        return False
    s.ask_name = not facts.has_name and not facts.name_asked_before and not name_asked
    candidate = facts.same_type(flow)
    if candidate is None:
        return False
    s.fields = _for_flow(given, flow)
    s.candidate_id = candidate.id
    s.step = STEP_CONFIRM_SAME
    return True


def _load(s: FlowState, inquiry: KnownInquiry) -> None:
    """Continue an existing inquiry. What she just wrote wins over what was recorded."""
    s.fields = {**inquiry.fields, **s.fields}
    s.asked = dict(inquiry.asked)
    s.ask_name = inquiry.ask_name
    s.inquiry_id = inquiry.id
    s.open_questions = [*inquiry.open_questions, *s.open_questions]


def _next(s: FlowState, settings: WorkflowSettings) -> list[str]:
    """The next details to ask, in order: up to fields_per_question details of the request,
    or the name alone. One that was asked enough times is recorded as missing.

    In a general-ask flow the bot asks once, in general (with the name, when it is needed),
    and whatever she then writes is recorded, with the rest listed as missing."""
    assert s.flow is not None
    if s.flow.value in settings.general_ask_flows:
        missing = s.missing()
        if s.asked.get(GENERAL, 0) > 0:
            return []
        if any(name != NAME for name in missing):
            return [GENERAL, *([NAME] if NAME in missing else [])]
        return [NAME] if NAME in missing and not s.asked.get(NAME) else []
    due = [
        name
        for name in s.missing()
        if s.asked.get(name, 0) < (1 if name == NAME else settings.max_asks_per_field)
    ]
    details = [name for name in due if name != NAME]
    if details:
        return details[: settings.fields_per_question]
    return due


def given_details(analysis: Analysis, name: str | None) -> dict[str, Any]:
    """The details in the analysis, the name she gave and whom the request is for."""
    given = {
        key: value
        for key, value in analysis.extracted.model_dump(mode="json").items()
        if value is not None and value != ""
    }
    if name:
        given[NAME] = name
    contact_for = _clean(analysis.contact_for)
    if contact_for:
        given[CONTACT_FOR] = contact_for
    return given


def _for_flow(given: dict[str, Any], flow: Flow) -> dict[str, Any]:
    allowed = flow_fields(flow)
    return {key: value for key, value in given.items() if key in allowed}


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value[:200] or None
