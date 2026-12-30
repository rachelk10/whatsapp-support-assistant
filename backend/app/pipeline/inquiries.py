"""Collection inquiries in the database: the state columns, the facts the Workflow needs,
writing an inquiry with its summaries, and the timer that saves an interrupted collection."""

import tomllib
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.answer_checks import ApprovedSources, CheckCode, check_answer
from app.config import get_settings
from app.models import Conversation, Customer, Inquiry, Message
from app.models.enums import (
    ConversationStatus,
    HandoffReason,
    InquiryPriority,
    InquirySource,
    InquiryStatus,
    InquiryType,
    MessageDirection,
    PartialReason,
    ProcessingStatus,
)
from app.pipeline.schemas import Color, HairType, Length, StylingService, UpgradeType
from app.pipeline.workflow import (
    CONTACT_FOR,
    FLOW_OF_TYPE,
    INQUIRY_TYPE,
    NAME,
    STEP_RECORDED,
    Facts,
    Flow,
    FlowState,
    InquiryWrite,
    KnownInquiry,
    flow_fields,
)

OPEN_STATUSES = (InquiryStatus.NEW, InquiryStatus.IN_PROGRESS, InquiryStatus.WAITING_CUSTOMER)
REOPENED_STATUSES = (InquiryStatus.DONE, InquiryStatus.CLOSED_NO_RESPONSE)
ENUM_FIELDS = {"color", "length", "hair_type", "upgrade_type", "styling_service"}
# Check codes that do not apply to one detail quoted inside a Hebrew template.
IGNORED_IN_DETAILS = {CheckCode.LANGUAGE, CheckCode.LENGTH}

Text = str | None


class _Details(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Text = None
    contact_for: Text = None


class PurchaseDetails(_Details):
    color: Color | None = None
    color_raw: Text = None
    length: Length | None = None
    length_cm: int | None = Field(default=None, gt=0, lt=200)
    # No longer asked or extracted; kept so that older inquiries still validate.
    hair_type: HairType | None = None
    model_or_image: Text = None
    preferences: Text = None


class UpgradeDetails(_Details):
    upgrade_type: UpgradeType | None = None
    wig_details: Text = None
    request_description: Text = None
    preferred_time: Text = None


class StylingDetails(_Details):
    styling_service: StylingService | None = None
    requested_time: Text = None
    additional_details: Text = None


DETAILS: dict[Flow, type[_Details]] = {
    Flow.PURCHASE: PurchaseDetails,
    Flow.UPGRADE: UpgradeDetails,
    Flow.STYLING: StylingDetails,
}


class HandoffDetails(_Details):
    """An inquiry handed to the secretary. Its details are kept when given, never asked."""

    issue_description: Text = None
    issue_time: Text = None
    order_reference: Text = None


# The details each handed-off type keeps, and those recorded as missing when not given
# (the order of a complaint only if there is one).
HANDOFF_FIELDS: dict[InquiryType, tuple[str, ...]] = {
    InquiryType.COMPLAINT: ("issue_description", "issue_time", "order_reference"),
    InquiryType.REFUND_WARRANTY: ("order_reference", "issue_description"),
}
# Listed as missing when not given. When it happened is kept if she says it, but its absence
# is not worth a line for the secretary.
HANDOFF_EXPECTED: dict[InquiryType, tuple[str, ...]] = {
    InquiryType.COMPLAINT: ("issue_description",),
    InquiryType.REFUND_WARRANTY: ("order_reference", "issue_description"),
}


def handoff_fields(inquiry_type: InquiryType, given: dict[str, Any]) -> dict[str, Any]:
    """The details of a handed-off inquiry, validated by its schema."""
    allowed = (NAME, CONTACT_FOR, *HANDOFF_FIELDS.get(inquiry_type, ()))
    fields = {name: given[name] for name in allowed if given.get(name)}
    return HandoffDetails.model_validate(fields).model_dump(mode="json", exclude_none=True)


def merge_handoff_fields(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Details she adds after the handoff. The analysis sees what was recorded and gives each
    detail it changes whole, rewritten with what she added, so a new value replaces the old
    one instead of being appended to it. Her own messages stay on the inquiry word for word."""
    return {**old, **{name: value for name, value in new.items() if value}}


def handoff_missing(inquiry_type: InquiryType, fields: dict[str, Any]) -> list[str]:
    return [name for name in HANDOFF_EXPECTED.get(inquiry_type, ()) if name not in fields]


def validated_fields(flow: Flow, fields: dict[str, Any]) -> dict[str, Any]:
    """The details of an inquiry, validated by the schema of its type."""
    return DETAILS[flow].model_validate(fields).model_dump(mode="json", exclude_none=True)


# --- State columns ---


def state_of(conversation: Conversation) -> FlowState:
    data = conversation.collected_data or {}
    return FlowState(
        flow=Flow(conversation.current_flow) if conversation.current_flow else None,
        step=conversation.step,
        also=list(data.get("also", [])),
        fields=dict(data.get("fields", {})),
        asked=dict(data.get("asked", {})),
        ask_name=bool(data.get("ask_name", False)),
        inquiry_id=conversation.current_inquiry_id,
        candidate_id=data.get("candidate_inquiry_id"),
        pending=dict(data.get("pending", {})),
        resume_step=data.get("resume_step"),
        open_questions=list(data.get("open_questions", [])),
        unclear=conversation.clarification_attempts,
        price_asks=int(data.get("price_asks", 0)),
    )


def store_state(conversation: Conversation, state: FlowState) -> None:
    conversation.current_flow = state.flow.value if state.flow else None
    conversation.step = state.step
    conversation.collected_data = {
        "fields": state.fields,
        "asked": state.asked,
        "also": state.also,
        "ask_name": state.ask_name,
        "candidate_inquiry_id": state.candidate_id,
        "pending": state.pending,
        "resume_step": state.resume_step,
        "open_questions": state.open_questions,
        "price_asks": state.price_asks,
    }
    conversation.missing_fields = state.missing()
    conversation.clarification_attempts = state.unclear
    conversation.current_inquiry_id = state.inquiry_id


async def load_facts(
    db: AsyncSession, conversation: Conversation, customer: Customer, state: FlowState
) -> Facts:
    inquiries = list(
        await db.scalars(
            select(Inquiry)
            .where(
                Inquiry.customer_id == customer.id,
                Inquiry.deleted_at.is_(None),
                Inquiry.type.in_(list(FLOW_OF_TYPE)),
            )
            .order_by(Inquiry.created_at.desc(), Inquiry.id.desc())
        )
    )
    days = get_settings().workflow.same_request_days
    since = await db.scalar(select(func.now() - timedelta(days=days)))
    known = tuple(
        KnownInquiry(
            id=inquiry.id,
            flow=FLOW_OF_TYPE[inquiry.type],
            same_conversation=inquiry.conversation_id == conversation.id,
            is_complete=inquiry.is_complete,
            fields=dict(inquiry.details.get("fields", {})),
            asked=dict(inquiry.details.get("asked", {})),
            ask_name=bool(inquiry.details.get("ask_name", False)),
            open_questions=list(inquiry.details.get("open_questions", [])),
        )
        for inquiry in inquiries
        if inquiry.status in OPEN_STATUSES
        and inquiry.id != state.inquiry_id
        and (inquiry.conversation_id == conversation.id or inquiry.created_at >= since)
    )
    return Facts(
        # The profile name is not her approved name, but it is enough not to ask for one.
        has_name=bool(customer.display_name or (customer.profile_name or "").strip()),
        name_asked_before=any(i.details.get("asked", {}).get(NAME) for i in inquiries),
        open_inquiries=known,
    )


# --- Summaries ---


@lru_cache
def _labels(path: Path) -> dict[str, Any]:
    with path.open("rb") as file:
        return tomllib.load(file)


def labels() -> dict[str, Any]:
    return _labels(get_settings().labels_file)


def _value_text(name: str, value: Any, *, whole: bool = False) -> str:
    if name in ENUM_FIELDS:
        return labels()["values"][name].get(value, str(value))
    text = " ".join(str(value).split())
    limit = get_settings().workflow.summary_value_characters
    return text if whole or len(text) <= limit else text[: limit - 1] + "…"


def _field_label(name: str) -> str:
    return labels()["fields"].get(name, name)


def _same_text(text: str) -> str:
    return " ".join(text.split()).strip(" .,;").casefold()


def shown_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """The details worth showing: a free-text detail that only repeats what another detail
    already shows (her word for the color when it is the color itself) is left out."""
    given = {name: value for name, value in fields.items() if value is not None and value != ""}
    # A chosen value (a color, a length) is what the secretary works with: it always stays.
    seen = {_same_text(_value_text(n, v)) for n, v in given.items() if n in ENUM_FIELDS}
    shown: dict[str, Any] = {}
    for name, value in given.items():
        if name not in ENUM_FIELDS:
            text = _same_text(_value_text(name, value, whole=True))
            if text in seen:
                continue
            seen.add(text)
        shown[name] = value
    return shown


def field_lines(fields: dict[str, Any]) -> list[str]:
    """Each recorded detail as "label: value", for the secretary."""
    return [
        f"{_field_label(name)}: {_value_text(name, value, whole=True)}"
        for name, value in shown_fields(fields).items()
    ]


def request_bot_summary(inquiry: Inquiry) -> None:
    """The inquiry changed: the Worker writes the model's summary again. Part of the caller's
    transaction, so a summary is never asked for a change that was rolled back."""
    inquiry.bot_summary_due_at = func.now()


def customer_summary(
    flow: Flow, fields: dict[str, Any], sources: ApprovedSources, language: str
) -> str:
    """The recorded details, one per line, for the summary template."""
    return recorded_lines(flow_fields(flow), fields, sources, language)


def recorded_lines(
    names: tuple[str, ...], fields: dict[str, Any], sources: ApprovedSources, language: str
) -> str:
    """The recorded details, one per line, for a template the customer receives.

    Built from the structured fields, not from model text. A free-text detail goes through
    the answer checks, so that a price, date, promise or contact detail the model put into a
    field never reaches the customer; such a detail is left out of the message only.
    """
    lines = []
    fields = shown_fields(fields)
    for name in names:
        if name not in fields:
            continue
        text = _value_text(name, fields[name])
        if name not in ENUM_FIELDS:
            violations = check_answer(text, sources, language)
            if any(v.code not in IGNORED_IN_DETAILS for v in violations):
                continue
        lines.append(f"{_field_label(name)}: {text}")
    return "\n".join(lines)


def secretary_summary(state: FlowState) -> str:
    """Two to four lines for the secretary, built from the structured fields only."""
    assert state.flow is not None
    words = labels()
    fields = shown_fields(state.fields)
    head = [words["flows"][state.flow.value]]
    for name in (NAME, CONTACT_FOR):
        if name in fields:
            head.append(f"{_field_label(name)}: {_value_text(name, fields[name])}")
    lines = [" · ".join(head)]
    recorded = [
        f"{_field_label(name)}: {_value_text(name, fields[name])}"
        for name in flow_fields(state.flow)
        if name in fields and name not in (NAME, CONTACT_FOR)
    ]
    if recorded:
        lines.append(f"{words['summary']['recorded']}: " + "; ".join(recorded))
    missing = state.missing()
    if missing:
        lines.append(f"{words['summary']['missing']}: " + ", ".join(map(_field_label, missing)))
    if state.open_questions:
        names = words["values"]["open_questions"]
        questions = ", ".join(names.get(q, q) for q in state.open_questions)
        lines.append(f"{_field_label('open_questions')}: {questions}")
    return "\n".join(lines)


def handoff_summary(
    inquiry_type: InquiryType,
    reason: HandoffReason | None,
    fields: dict[str, Any],
    customer_name: str | None,
) -> str:
    """Two to four lines for the secretary about an inquiry the bot did not collect,
    built from the structured fields only."""
    words = labels()
    type_text = words["types"].get(inquiry_type.value, inquiry_type.value)
    head = [type_text]
    name = fields.get(NAME) or customer_name
    if name:
        head.append(f"{_field_label(NAME)}: {_value_text(NAME, name)}")
    if CONTACT_FOR in fields:
        contact_for = _value_text(CONTACT_FOR, fields[CONTACT_FOR])
        head.append(f"{_field_label(CONTACT_FOR)}: {contact_for}")
    lines = [" · ".join(head)]
    shown = shown_fields(fields)
    if reason is not None:
        reason_text = words["reasons"].get(reason.value, reason.value)
        if reason_text != type_text:
            lines.append(f"{words['summary']['reason']}: {reason_text}")
    # What happened is the heart of a handed-off inquiry: it is shown whole.
    recorded = [
        f"{_field_label(n)}: {_value_text(n, shown[n], whole=n == 'issue_description')}"
        for n in HANDOFF_FIELDS.get(inquiry_type, ())
        if n in shown
    ]
    if recorded:
        lines.append(f"{words['summary']['recorded']}: " + "; ".join(recorded))
    missing = handoff_missing(inquiry_type, fields)
    if missing:
        lines.append(f"{words['summary']['missing']}: " + ", ".join(map(_field_label, missing)))
    return "\n".join(lines)


# --- Writing ---


async def write_collection_inquiry(
    db: AsyncSession, conversation: Conversation, write: InquiryWrite
) -> Inquiry:
    """Create or update the inquiry of a collection. Part of the caller's transaction."""
    state = write.state
    assert state.flow is not None
    details = {
        "fields": validated_fields(state.flow, state.fields),
        "asked": state.asked,
        "ask_name": state.ask_name,
        "open_questions": state.open_questions,
    }
    inquiry = None
    changed = True
    if state.inquiry_id is not None:
        inquiry = await db.get(Inquiry, state.inquiry_id, with_for_update=True)
        if inquiry is not None and inquiry.deleted_at is not None:
            inquiry = None
    if inquiry is None:
        inquiry = Inquiry(
            customer_id=conversation.customer_id,
            conversation_id=conversation.id,
            type=INQUIRY_TYPE[state.flow],
            status=InquiryStatus.NEW,
            priority=InquiryPriority.NORMAL,
            source=InquirySource.BOT,
            partial_reason=write.partial_reason,
        )
        db.add(inquiry)
    elif (
        inquiry.details.get("fields") != details["fields"]
        or inquiry.details.get("open_questions", []) != details["open_questions"]
        or inquiry.is_complete != write.complete
    ):
        # The secretary sees that the content changed after the inquiry was created. An
        # inquiry in handling keeps its status; a handled one is reopened.
        inquiry.updated_after_creation = True
        if inquiry.status in REOPENED_STATUSES:
            inquiry.status = InquiryStatus.IN_PROGRESS
            inquiry.closed_at = None
    else:
        changed = False
    inquiry.details = details
    inquiry.missing_fields = state.missing()
    inquiry.is_complete = write.complete
    if write.complete:
        inquiry.partial_reason = None
    elif inquiry.partial_reason is None:
        inquiry.partial_reason = write.partial_reason or PartialReason.TOPIC_SWITCH
    inquiry.contact_for = state.fields.get(CONTACT_FOR)
    if changed:
        request_bot_summary(inquiry)
    inquiry.summary = secretary_summary(state)
    await db.flush()
    return inquiry


async def cancel_inquiry(db: AsyncSession, inquiry_id: int) -> None:
    inquiry = await db.get(Inquiry, inquiry_id, with_for_update=True)
    if inquiry is not None and inquiry.status in OPEN_STATUSES:
        inquiry.status = InquiryStatus.CANCELLED_BY_CUSTOMER
        inquiry.closed_at = func.now()


async def create_idle_partials(db: AsyncSession) -> int:
    """A collection with no customer message for idle_partial_hours becomes a partial
    inquiry (idle_timeout). The state stays active, so she can go on. Runs once a minute;
    the linked inquiry makes a second run do nothing."""
    hours = get_settings().workflow.idle_partial_hours
    # Not while messages wait for processing: that round owns the state.
    unprocessed = (
        select(Message.id)
        .where(
            Message.conversation_id == Conversation.id,
            Message.direction == MessageDirection.INBOUND,
            Message.processing_status.in_([ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]),
        )
        .exists()
    )
    conversations = list(
        await db.scalars(
            select(Conversation)
            .where(
                Conversation.status == ConversationStatus.ACTIVE,
                Conversation.deleted_at.is_(None),
                Conversation.current_flow.is_not(None),
                Conversation.current_inquiry_id.is_(None),
                Conversation.step.is_distinct_from(STEP_RECORDED),
                Conversation.last_customer_message_at < func.now() - timedelta(hours=hours),
                ~unprocessed,
            )
            .with_for_update(skip_locked=True, key_share=True)
        )
    )
    created = 0
    for conversation in conversations:
        state = state_of(conversation)
        if not state.has_details():
            continue
        write = InquiryWrite(state, complete=False, partial_reason=PartialReason.IDLE_TIMEOUT)
        inquiry = await write_collection_inquiry(db, conversation, write)
        conversation.current_inquiry_id = inquiry.id
        conversation.version += 1
        created += 1
    await db.commit()
    return created
