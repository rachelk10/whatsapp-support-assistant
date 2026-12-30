"""The message processing pipeline, run by the Worker.

1. Claim: a conversation whose last customer message is older than the debounce interval.
   Its pending messages move to processing, committed, so that no other round takes them.
2. Pre-checks: blocked customer, rate limit, human handling, repeated failure. In a
   conversation the secretary took over, one handled_ack message is sent in each period the
   bot is active, and nothing else. Messages that waited while the bot was not active get
   one after_hours_check message first, or, when too old, become an inquiry unanswered.
   After a handoff by the bot and before the secretary takes over, the bot goes on
   answering, and what the customer adds goes to the handed-off inquiry (a follow-up).
3. Context, analysis (LLM), the server's decision, wording (LLM) and the answer checks.
   No transaction is open while the model works.
4. Check before writing, under the conversation lock: if the secretary took over meanwhile
   the answer is cancelled; if the customer wrote again the round starts over (at most
   max_restarts times). Otherwise the outgoing messages, the inquiry and the state are
   written in one transaction.
"""

import copy
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.answer_checks import ApprovedSources, Violation, check_answer
from app.bot_hours import BotMode, BotPeriod, current_period, is_bot_active, last_closure
from app.config import get_settings
from app.inbox import RECEIVED_MODE, SEEN_BY_SECRETARY
from app.knowledge import load_knowledge
from app.llm.service import LLMFailed, LLMService
from app.logging import correlation_id
from app.models import Conversation, Customer, Inquiry, KnowledgeDocument, Message
from app.models.enums import (
    ConversationStatus,
    DeliveryStatus,
    HandoffReason,
    InquiryPriority,
    InquirySource,
    InquiryStatus,
    InquiryType,
    MessageDirection,
    MessageType,
    ProcessingStatus,
    SenderRole,
)
from app.notifications import Failure, queue_failure_alert, queue_urgent_alert
from app.pipeline.decide import (
    NEEDS_KNOWLEDGE,
    URGENT_WORDING,
    FollowUp,
    HandoffPlan,
    InquiryPlan,
    Outcome,
    OutgoingText,
    inquiry_type_for,
    price_pressure_plan,
    template_outcome,
)
from app.pipeline.inquiries import (
    HANDOFF_FIELDS,
    REOPENED_STATUSES,
    cancel_inquiry,
    customer_summary,
    handoff_fields,
    handoff_missing,
    handoff_summary,
    labels,
    load_facts,
    merge_handoff_fields,
    recorded_lines,
    request_bot_summary,
    state_of,
    store_state,
    write_collection_inquiry,
)
from app.pipeline.schemas import Analysis, Answer, Intent, Language
from app.pipeline.workflow import (
    FIELD_HINTS,
    FLOW_DESCRIPTIONS,
    GENERAL,
    NAME,
    STEP_CONFIRM_SAME,
    STEP_CONFIRM_SEPARATE,
    STEP_RECORDED,
    Action,
    Decision,
    Facts,
    FlowState,
    InquiryWrite,
    decide,
    given_details,
    leave,
    record_question,
)
from app.prompts import Prompt, load_prompt
from app.templates import (
    WITH_RETURN_TIME,
    TemplateKey,
    render_with_return_time,
    return_time,
)

logger = logging.getLogger(__name__)

LANGUAGE_NAMES = {Language.HEBREW: "Hebrew", Language.ENGLISH: "English"}
ROLE_NAMES = {
    SenderRole.CUSTOMER: "customer",
    SenderRole.BOT: "assistant",
    SenderRole.SECRETARY: "secretary",
    SenderRole.SYSTEM: "system",
}
# Model failures the administrator is emailed about.
FAILURES = {"unavailable": Failure.LLM_UNAVAILABLE, "budget": Failure.LLM_BUDGET}
# Why the inquiry was handed off, for the wording of the handoff message.
REASON_DESCRIPTIONS = {
    HandoffReason.COMPLAINT: "a complaint",
    HandoffReason.REFUND_WARRANTY: "a refund or warranty request",
    HandoffReason.HUMAN_REQUESTED: "she asked to talk with a person",
    HandoffReason.ORDER_STATUS: "a question about an existing order",
    HandoffReason.APPOINTMENT_CHANGE: "a change or cancellation of an appointment",
    HandoffReason.OUT_OF_SCOPE: "a request the bot does not handle",
    HandoffReason.UNCLEAR_X3: "the bot could not understand her messages",
    HandoffReason.PRICE_PRESSURE: "she asked for a price, which only the secretary can give",
}
CHECK_DESCRIPTIONS = {
    "empty": "The answer was empty.",
    "length": "The answer was too long. Keep it under 500 characters.",
    "language": "The answer was not in the customer's language.",
    "money": "It contained a price or amount that is not in the knowledge base",
    "number": "It contained a number that is not in the knowledge base",
    "date_time": "It contained a date, day or time that is not in the knowledge base",
    "phone": "It contained a phone number that is not in the knowledge base",
    "contact": "It contained an address, email or link that is not in the knowledge base",
    "promise": "It contained a promise or commitment",
}


@dataclass
class Claim:
    conversation_id: int
    # Empty when the round was settled at claim time (skipped or failed messages).
    message_ids: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class PendingHandoff:
    """The inquiry the bot handed to the secretary, before she took the conversation over."""

    inquiry_id: int
    type: InquiryType
    # The details recorded on it so far, so that what she adds is merged into them.
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class Context:
    conversation_id: int
    customer_phone: str | None
    # The approved name, for the secretary's summary.
    customer_name: str | None
    history: list[tuple[SenderRole, str]]
    current: list[str]
    customer_texts: list[str]
    knowledge: list[KnowledgeDocument]
    state: FlowState
    facts: Facts
    # The bot has not written in this conversation yet: the greeting opens its reply.
    first_reply: bool = False
    pending: PendingHandoff | None = None
    # How many of `current` she wrote before after_hours_check; the rest reply to it.
    before_check: int = 0
    # When the secretary is back at work, in words ("מחר ב-9:00"), or None when unknown.
    secretary_returns: str | None = None


async def process_next(llm: LLMService) -> bool:
    """Process one conversation if one is ready. Returns whether anything was done."""
    sessionmaker = llm.sessionmaker
    async with sessionmaker() as db:
        claim = await claim_next(db)
    if claim is None:
        return False
    if not claim.message_ids:
        return True
    token = correlation_id.set(uuid.uuid4().hex)
    try:
        await process_claim(llm, claim)
    except Exception:
        # The messages return to pending. claim_next fails them after max_attempts.
        logger.exception("message processing failed")
        async with sessionmaker() as db:
            await _release(db, claim)
    finally:
        correlation_id.reset(token)
    return True


async def claim_next(db: AsyncSession) -> Claim | None:
    settings = get_settings().pipeline
    now = await db.scalar(select(func.now()))
    if not await is_bot_active(db, now):
        return None

    pending = and_(
        Message.direction == MessageDirection.INBOUND,
        Message.processing_status == ProcessingStatus.PENDING,
    )
    latest = (
        select(Message.conversation_id, func.max(Message.created_at).label("latest"))
        .where(pending)
        .group_by(Message.conversation_id)
        .subquery()
    )
    busy = (
        select(Message.id)
        .where(
            Message.conversation_id == Conversation.id,
            Message.processing_status == ProcessingStatus.PROCESSING,
        )
        .exists()
    )
    conversation = await db.scalar(
        select(Conversation)
        .join(latest, latest.c.conversation_id == Conversation.id)
        .where(
            latest.c.latest <= now - timedelta(seconds=settings.debounce_seconds),
            ~busy,
            # After after_hours_check the messages wait for her reply.
            or_(
                Conversation.last_after_hours_check_at.is_(None),
                latest.c.latest > Conversation.last_after_hours_check_at,
            ),
        )
        .order_by(latest.c.latest)
        .limit(1)
        # NO KEY UPDATE, so that saving a new message in this conversation is not blocked.
        .with_for_update(skip_locked=True, key_share=True, of=Conversation)
    )
    if conversation is None:
        await db.rollback()
        return None
    messages = list(
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id, pending)
            .order_by(Message.created_at, Message.id)
            .with_for_update()
        )
    )
    claim = Claim(conversation.id)
    period = await current_period(db, now)

    reason = await _skip_reason(db, conversation)
    if reason is not None:
        for message in messages:
            message.processing_status = ProcessingStatus.SKIPPED
            message.extra = {**message.extra, "skip_reason": reason}
        if reason == "human_handling" and await _needs_handled_ack(
            db, conversation, messages, period
        ):
            # The bot is active: once, she is told that the secretary has her inquiry.
            ack = OutgoingText("", TemplateKey.HANDLED_ACK)
            db.add(
                await _bot_message(
                    db, conversation, [ack], {}, DeliveryStatus.QUEUED, {"handoff": True}
                )
            )
            conversation.last_handoff_ack_at = now
            conversation.version += 1
        await db.commit()
        return claim

    waited = _waited(conversation, messages, period)
    if waited:
        if await _too_old(db, waited, now):
            await _unanswered_inquiry(db, conversation, waited)
            messages = [m for m in messages if m not in waited]
            if not messages:
                await db.commit()
                return claim
        else:
            # Before anything else, once: did she already get an answer? Her reply is
            # processed together with these messages.
            check = OutgoingText("", TemplateKey.AFTER_HOURS_CHECK)
            db.add(await _bot_message(db, conversation, [check], {}, DeliveryStatus.QUEUED))
            conversation.last_after_hours_check_at = now
            conversation.version += 1
            await db.commit()
            return claim

    if any(message.attempts >= settings.max_attempts for message in messages):
        for message in messages:
            message.processing_status = ProcessingStatus.FAILED
        conversation.human_handling = True
        conversation.awaiting_human = True
        conversation.version += 1
        await queue_failure_alert(db, Failure.PROCESSING)
        await db.commit()
        logger.error(
            "messages failed repeatedly; conversation handed to the secretary",
            extra={"fields": {"conversation_id": conversation.id}},
        )
        return claim

    for message in messages:
        message.processing_status = ProcessingStatus.PROCESSING
        message.processing_started_at = now
        message.attempts += 1
    await db.commit()
    claim.message_ids = [message.id for message in messages]
    return claim


async def _needs_handled_ack(
    db: AsyncSession, conversation: Conversation, messages: list[Message], period: BotPeriod
) -> bool:
    """Once in each period the bot is active, and not when the secretary already answered
    after her messages or pressed "I'm handling it" after them."""
    messages = [m for m in messages if not m.extra.get(SEEN_BY_SECRETARY)]
    if not messages:
        return False
    acked = conversation.last_handoff_ack_at
    if acked is not None and acked >= period.since:
        return False
    answered = await db.scalar(
        select(Message.id)
        .where(
            Message.conversation_id == conversation.id,
            Message.sender_role == SenderRole.SECRETARY,
            Message.created_at >= max(m.created_at for m in messages),
        )
        .limit(1)
    )
    return answered is None


def _waited(
    conversation: Conversation, messages: list[Message], period: BotPeriod
) -> list[Message]:
    """Messages that arrived while the secretary was available or on a closed day and were
    not answered: the secretary did not write after them (that turns human_handling on), and
    after_hours_check was not sent yet in this period."""
    if conversation.human_handling or period.mode != BotMode.ACTIVE:
        return []
    checked = conversation.last_after_hours_check_at
    if checked is not None and checked >= period.since:
        return []
    inactive = (BotMode.SECRETARY_AVAILABLE.value, BotMode.CLOSED.value)
    return [m for m in messages if m.extra.get(RECEIVED_MODE) in inactive]


async def _too_old(db: AsyncSession, waited: list[Message], now: datetime) -> bool:
    """The newest of them is older than the maximum age. A message that arrived on a closed
    day is counted from the end of the closure."""
    newest = max(waited, key=lambda m: m.created_at)
    since = newest.created_at
    closure = await last_closure(db)
    if (
        newest.extra.get(RECEIVED_MODE) == BotMode.CLOSED.value
        and closure is not None
        and closure[0] <= since < closure[1]
    ):
        since = closure[1]
    max_age = timedelta(hours=get_settings().pipeline.backlog_max_age_hours)
    return now - since > max_age


async def _unanswered_inquiry(
    db: AsyncSession, conversation: Conversation, waited: list[Message]
) -> None:
    """Too old to answer: an out_of_scope inquiry with her messages as she wrote them, and no
    model analysis. Nothing is sent to her."""
    customer = await db.get(Customer, conversation.customer_id)
    assert customer is not None
    texts = [_message_text(m) for m in waited]
    hours = get_settings().pipeline.backlog_max_age_hours
    note = labels()["summary"]["too_old"].replace("{hours}", f"{hours:g}")
    summary = handoff_summary(
        InquiryType.OTHER, HandoffReason.OUT_OF_SCOPE, {}, customer.display_name
    )
    inquiry = Inquiry(
        customer_id=conversation.customer_id,
        conversation_id=conversation.id,
        type=InquiryType.OTHER,
        status=InquiryStatus.NEW,
        priority=InquiryPriority.NORMAL,
        details={
            "message_ids": [m.id for m in waited],
            "fields": {"issue_description": "\n".join(texts)},
        },
        source=InquirySource.BOT,
        handoff_reason=HandoffReason.OUT_OF_SCOPE,
        summary=f"{summary}\n{note}",
        missing_fields=[],
    )
    db.add(inquiry)
    _finish(waited, ProcessingStatus.SKIPPED, "too_old")
    conversation.awaiting_human = True
    conversation.version += 1


async def _skip_reason(db: AsyncSession, conversation: Conversation) -> str | None:
    """Messages that are saved and wait for the secretary, without processing."""
    customer = await db.get(Customer, conversation.customer_id)
    assert customer is not None
    if customer.is_blocked:
        return "blocked"
    if conversation.human_handling and conversation.pending_handoff_inquiry_id is None:
        return "human_handling"
    limits = get_settings().pipeline
    for period, limit in (
        (timedelta(hours=1), limits.rate_limit_per_hour),
        (timedelta(days=1), limits.rate_limit_per_day),
    ):
        count = await db.scalar(
            select(func.count(Message.id))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Conversation.customer_id == customer.id,
                Message.direction == MessageDirection.INBOUND,
                Message.created_at > func.now() - period,
            )
        )
        if count > limit:
            return "rate_limit"
    return None


async def process_claim(llm: LLMService, claim: Claim) -> None:
    max_restarts = get_settings().pipeline.max_restarts
    for round_number in range(max_restarts + 1):
        async with llm.sessionmaker() as db:
            context = await load_context(db, claim)
        outcome = await prepare_outcome(llm, context)
        async with llm.sessionmaker() as db:
            restart = await write_outcome(
                db, claim, outcome, may_restart=round_number < max_restarts
            )
        if not restart:
            return


async def load_context(db: AsyncSession, claim: Claim) -> Context:
    conversation = await db.get(Conversation, claim.conversation_id)
    assert conversation is not None
    customer = await db.get(Customer, conversation.customer_id)
    assert customer is not None
    messages = list(
        await db.scalars(
            select(Message)
            .where(
                Message.conversation_id == conversation.id,
                Message.delivery_status.is_distinct_from(DeliveryStatus.CANCELLED),
            )
            .order_by(Message.created_at, Message.id)
        )
    )
    claimed = set(claim.message_ids)
    history = [
        (message.sender_role, _message_text(message))
        for message in messages
        if message.id not in claimed
    ][-get_settings().llm.history_messages :]
    state = state_of(conversation)
    current = [m for m in messages if m.id in claimed]
    checked = conversation.last_after_hours_check_at
    before_check = 0
    if checked is not None and any(m.created_at >= checked for m in current):
        before_check = sum(1 for m in current if m.created_at < checked)
    pending = None
    if conversation.pending_handoff_inquiry_id is not None:
        inquiry = await db.get(Inquiry, conversation.pending_handoff_inquiry_id)
        if inquiry is not None and inquiry.deleted_at is None:
            pending = PendingHandoff(
                inquiry.id, inquiry.type, dict(inquiry.details.get("fields", {}))
            )
    return Context(
        conversation_id=conversation.id,
        customer_phone=customer.phone_e164,
        customer_name=customer.display_name,
        history=history,
        current=[_message_text(m) for m in current],
        customer_texts=[m.text or "" for m in messages if m.sender_role == SenderRole.CUSTOMER],
        knowledge=await load_knowledge(db),
        state=state,
        facts=await load_facts(db, conversation, customer, state),
        first_reply=not any(m.sender_role == SenderRole.BOT for m in messages),
        pending=pending,
        before_check=before_check,
        secretary_returns=await return_time(db, await db.scalar(select(func.now()))),
    )


def _message_text(message: Message) -> str:
    if message.type == MessageType.TEXT:
        return message.text or ""
    return f"[{message.type.value}]"


async def prepare_outcome(llm: LLMService, context: Context) -> Outcome:
    """The model calls and the server's decision. Nothing is written here."""
    business_name = get_settings().business_name
    prompt = load_prompt("analysis")
    debug: dict[str, Any] = {"model": llm.model, "prompts": {prompt.name: prompt.version}}
    try:
        result = await llm.call(
            purpose="analysis",
            prompt=prompt,
            system=prompt.render(business_name=business_name),
            user=_conversation_block(context),
            schema=Analysis,
            conversation_id=context.conversation_id,
        )
    except LLMFailed as exc:
        decision = Decision(Action.HANDOFF, copy.deepcopy(context.state))
        outcome = _llm_failure(InquiryType.OTHER, exc, debug)
        leave(decision)
        outcome.workflow = decision
        _describe_inquiry(outcome, context, None)
        if context.pending is not None:
            _as_follow_up(outcome, context.pending, {})
        return outcome
    analysis = result.output
    debug["analysis"] = analysis.model_dump(mode="json")
    if analysis.intent == Intent.ALREADY_ANSWERED:
        if context.before_check and context.pending is None:
            return await _already_answered(llm, context, analysis, debug)
        # Only an answer to after_hours_check means that.
        analysis.intent = Intent.GREETING_OR_OFFTOPIC

    decision = decide(context.state, analysis, context.facts, get_settings().workflow)
    debug["workflow"] = {
        "action": decision.action.value,
        "step": decision.state.step,
        "asking": decision.state.asking(),
    }
    pending = context.pending
    if pending is not None and decision.action != Action.ANSWER:
        # Anything but a question the bot can answer goes to the secretary's inquiry. No
        # collection starts: the state stays as it is.
        return await _follow_up(llm, context, pending, analysis, debug)
    outcome = await _act(llm, context, analysis, decision, debug)
    if outcome.handoff and decision.action != Action.HANDOFF:
        # The answer failed: the collection so far is kept for the secretary.
        leave(decision)
    outcome.workflow = decision
    _describe_inquiry(outcome, context, analysis)
    if pending is not None and outcome.handoff:
        # The secretary already has this conversation: no second inquiry and no new alert.
        _as_follow_up(outcome, pending, _follow_up_fields(pending, analysis))
    return outcome


async def _already_answered(
    llm: LLMService, context: Context, analysis: Analysis, debug: dict[str, Any]
) -> Outcome:
    """She already got an answer to the messages that waited: thanks, and no inquiry. The
    collection state stays as it is."""
    debug["decision"] = "already_answered"
    text = await _word(llm, context, analysis, "answer_already_answered", {}, debug)
    message = OutgoingText(text) if text else OutgoingText("", TemplateKey.ALREADY_ANSWERED)
    return Outcome(messages=[message], debug=debug, failure=_failure_in(debug))


def _follow_up_fields(pending: PendingHandoff, analysis: Analysis) -> dict[str, Any]:
    return handoff_fields(pending.type, given_details(analysis, analysis.customer_name))


def _as_follow_up(outcome: Outcome, pending: PendingHandoff, fields: dict[str, Any]) -> None:
    outcome.inquiry = None
    outcome.handoff = False
    outcome.follow_up = FollowUp(pending.inquiry_id, fields)


async def _follow_up(
    llm: LLMService,
    context: Context,
    pending: PendingHandoff,
    analysis: Analysis,
    debug: dict[str, Any],
) -> Outcome:
    """A reply in the model's words after the handoff. When it cannot be worded safely, the
    fixed handled_ack message."""
    debug["decision"] = "follow_up"
    follow_up = FollowUp(pending.inquiry_id, _follow_up_fields(pending, analysis))
    values = {"inquiry": pending.type.value.replace("_", " "), "when": _when(context)}
    text = await _word(llm, context, analysis, "answer_handoff", values, debug)
    message = OutgoingText(text) if text else OutgoingText("", TemplateKey.HANDLED_ACK)
    return Outcome(messages=[message], follow_up=follow_up, debug=debug, failure=_failure_in(debug))


async def _word(
    llm: LLMService,
    context: Context,
    analysis: Analysis,
    part_name: str,
    values: dict[str, str],
    debug: dict[str, Any],
) -> str | None:
    """A message in the model's words for a moment the server decided (a handoff, a recorded
    request, a follow-up), checked like any other answer and rephrased once. None: send the
    fixed template instead. A model failure is noted in debug["llm_failure"]."""
    if analysis.language == Language.OTHER:
        return None
    settings = get_settings()
    prompt = load_prompt("answer")
    part = load_prompt(part_name)
    combined = Prompt(f"{prompt.name}+{part.name}", prompt.text, f"{prompt.version}+{part.version}")
    debug["prompts"][combined.name] = combined.version
    section = part.render(**values)
    # The secretary's return time may be said only where the prompt gives it.
    sources = _sources(context, context.secretary_returns if "when" in values else None)
    correction = ""
    for _ in range(2):
        system = combined.render(
            business_name=settings.business_name,
            knowledge=_knowledge_block(context.knowledge),
            intent=analysis.intent.value,
            language=LANGUAGE_NAMES.get(analysis.language, "Hebrew"),
            collection=section,
            first_reply="yes" if context.first_reply else "no",
            correction=correction,
        )
        try:
            result = await llm.call(
                purpose="answer",
                prompt=combined,
                system=system,
                user=_conversation_block(context),
                schema=Answer,
                conversation_id=context.conversation_id,
            )
        except LLMFailed as exc:
            debug["llm_failure"] = exc.reason
            return None
        text = result.output.text.strip()
        if not text:
            return None
        violations = check_answer(text, sources, analysis.language.value)
        debug.setdefault("checks", []).append(
            [{"code": v.code.value, "value": v.value} for v in violations]
        )
        if not violations:
            return text
        await llm.mark_blocked(result.log_id, [v.code.value for v in violations])
        debug.setdefault("blocked_answers", []).append(text)
        correction = _correction(violations)
    return None


def _failure_in(debug: dict[str, Any]) -> str | None:
    return FAILURES.get(debug.get("llm_failure", ""))


def _describe_inquiry(outcome: Outcome, context: Context, analysis: Analysis | None) -> None:
    """The details, missing fields and summary of the inquiry the round creates, from the
    structured analysis only."""
    plan = outcome.inquiry
    if plan is None:
        return
    given = given_details(analysis, analysis.customer_name) if analysis else {}
    plan.fields = handoff_fields(plan.type, given)
    plan.missing = handoff_missing(plan.type, plan.fields)
    plan.summary = handoff_summary(plan.type, plan.reason, plan.fields, context.customer_name)


async def _act(
    llm: LLMService,
    context: Context,
    analysis: Analysis,
    decision: Decision,
    debug: dict[str, Any],
) -> Outcome:
    match decision.action:
        case Action.HANDOFF:
            plan = decision.handoff
            assert plan is not None
            debug["decision"] = "handoff"
            return await _handoff(llm, plan, context, analysis, debug)
        case Action.CANCEL:
            return _fixed(TemplateKey.CANCEL_CONFIRMATION, debug)
        case Action.CONFIRM_SAME:
            return _fixed(TemplateKey.CONFIRM_SAME_REQUEST, debug)
        case Action.CONFIRM_SEPARATE:
            return _fixed(TemplateKey.CONFIRM_SEPARATE_REQUEST, debug)
        case Action.RECORD:
            return await _record(llm, context, analysis, decision, debug)
        case Action.ANSWER | Action.ASK:
            return await _answer(llm, context, analysis, decision, debug)


async def _handoff(
    llm: LLMService,
    plan: HandoffPlan,
    context: Context,
    analysis: Analysis,
    debug: dict[str, Any],
) -> Outcome:
    """One message: that the secretary has it, and what was recorded, if anything. Worded by
    the model; the fixed templates when its wording cannot be used."""
    urgent = plan.reason in URGENT_WORDING
    template = TemplateKey.ESCALATION_URGENT if urgent else TemplateKey.ESCALATION
    outcome = template_outcome(
        template, plan.type, plan.priority, plan.reason, handoff=True, debug=debug
    )
    summary = ""
    names = HANDOFF_FIELDS.get(plan.type)
    if names:
        fields = handoff_fields(plan.type, given_details(analysis, None))
        summary = recorded_lines(names, fields, _sources(context), analysis.language.value)
        if summary:
            recorded = OutgoingText("", TemplateKey.HANDOFF_RECORDED, {"summary": summary})
            outcome.messages.insert(0, recorded)
    reason = REASON_DESCRIPTIONS.get(plan.reason, "a request for the secretary")
    values = {"reason": reason, "recorded": summary or "(none)", "when": _when(context)}
    text = await _word(llm, context, analysis, "answer_handoff_notice", values, debug)
    if text:
        outcome.messages = [OutgoingText(text)]
    outcome.failure = _failure_in(debug)
    return outcome


def _fixed(template: TemplateKey, debug: dict[str, Any]) -> Outcome:
    debug["decision"] = template.value
    return Outcome(messages=[OutgoingText("", template)], debug=debug)


async def _record(
    llm: LLMService,
    context: Context,
    analysis: Analysis,
    decision: Decision,
    debug: dict[str, Any],
) -> Outcome:
    """The inquiry is created or updated: what was recorded, in the model's words, or the
    fixed summary when its wording cannot be used."""
    messages: list[OutgoingText] = []
    if analysis.intent in NEEDS_KNOWLEDGE:
        # A question in the same message is answered first.
        side = await _answer(llm, context, analysis, decision, debug)
        if side.handoff:
            return side
        messages += side.messages
    write = decision.writes[-1]
    assert write.state.flow is not None
    summary = customer_summary(
        write.state.flow, write.state.fields, _sources(context), analysis.language.value
    )
    created = write.state.inquiry_id is None
    template = TemplateKey.SUMMARY_CREATED if created else TemplateKey.INQUIRY_UPDATED
    debug["decision"] = template.value
    values = {
        "change": "recorded" if created else "updated",
        "flow": FLOW_DESCRIPTIONS[write.state.flow],
        "recorded": summary or "(none)",
        "when": _when(context),
    }
    text = await _word(llm, context, analysis, "answer_recorded", values, debug)
    messages.append(
        OutgoingText(text) if text else OutgoingText("", template, {"summary": summary})
    )
    return Outcome(messages=messages, debug=debug, awaiting_human=True, failure=_failure_in(debug))


def _when(context: Context) -> str:
    return context.secretary_returns or "unknown"


def _sources(context: Context, secretary_returns: str | None = None) -> ApprovedSources:
    settings = get_settings()
    extra = [secretary_returns] if secretary_returns else []
    return ApprovedSources(
        knowledge="\n".join(
            [settings.business_name]
            + [f"{d.title}\n{d.content}" for d in context.knowledge]
            + extra
        ),
        customer_text="\n".join(context.customer_texts),
        customer_phone=context.customer_phone,
    )


def _note_question(decision: Decision, intent: Intent) -> None:
    """A question the knowledge base does not answer, in the middle of a request, is recorded
    in the request's inquiry instead of opening another one."""
    decision.state = record_question(decision.state, intent)
    questions = decision.state.open_questions
    linked = [w for w in decision.writes if w.link]
    for write in linked:
        write.state.open_questions = list(questions)
    if not linked and decision.state.inquiry_id is not None:
        complete = decision.state.step == STEP_RECORDED
        state = copy.deepcopy(decision.state)
        decision.writes.append(InquiryWrite(state, complete=complete, link=True))


def _ask_detail(names: list[str]) -> OutgoingText:
    if GENERAL in names:
        key = TemplateKey.ASK_GENERAL_AND_NAME if NAME in names else TemplateKey.ASK_GENERAL
        return OutgoingText("", key)
    fields = labels()["fields"]
    words = [fields.get(name, name) for name in names]
    joined = " ו".join(words) if len(words) == 2 else ", ".join(words)
    return OutgoingText("", TemplateKey.ASK_DETAIL, {"field": joined})


def _answer_prompt(decision: Decision) -> tuple[Prompt, str]:
    """The answer prompt, with the collection section when a detail is asked."""
    prompt = load_prompt("answer")
    state = decision.state
    if decision.action != Action.ASK:
        return prompt, ""
    assert state.flow is not None and state.asking()
    part = load_prompt("answer_collection")
    fields = "; ".join(f"{name} ({FIELD_HINTS[name]})" for name in state.asking())
    section = part.render(flow=FLOW_DESCRIPTIONS[state.flow], field=fields)
    combined = Prompt(f"{prompt.name}+{part.name}", prompt.text, f"{prompt.version}+{part.version}")
    return combined, section


async def _answer(
    llm: LLMService,
    context: Context,
    analysis: Analysis,
    decision: Decision,
    debug: dict[str, Any],
) -> Outcome:
    """A free-form answer from the knowledge base, or, when collecting, the next question."""
    settings = get_settings()
    prompt, collection = _answer_prompt(decision)
    ask = decision.state.asking() if decision.action == Action.ASK else None
    in_flow = decision.state.flow is not None
    debug["prompts"][prompt.name] = prompt.version
    inquiry_type = inquiry_type_for(analysis.intent)
    known_ids = {document.id for document in context.knowledge}
    sources = _sources(context)
    is_price = analysis.intent == Intent.PRICE_QUESTION
    # Each consecutive price question after the first one presses for a price.
    presses = max(decision.state.price_asks - 1, 0) if is_price else 0
    no_answer = TemplateKey.NO_INFORMATION
    if is_price:
        no_answer = TemplateKey.PRICE_PRESSURE if presses else TemplateKey.PRICE_RESPONSE
    checks: list[list[dict[str, str]]] = []
    blocked: list[str] = []
    correction = ""
    for _ in range(2):
        system = prompt.render(
            business_name=settings.business_name,
            knowledge=_knowledge_block(context.knowledge),
            intent=analysis.intent.value,
            language=LANGUAGE_NAMES.get(analysis.language, "Hebrew"),
            collection=collection,
            first_reply="yes" if context.first_reply else "no",
            correction=correction,
        )
        try:
            result = await llm.call(
                purpose="answer",
                prompt=prompt,
                system=system,
                user=_conversation_block(context),
                schema=Answer,
                conversation_id=context.conversation_id,
            )
        except LLMFailed as exc:
            return _llm_failure(inquiry_type, exc, debug)
        answer = result.output
        used = [i for i in answer.knowledge_ids if i in known_ids]
        debug["answer"] = {"found_in_knowledge": answer.found_in_knowledge, "knowledge_ids": used}
        # A question the knowledge base does not answer. Without a record id, an answer to a
        # question is not trusted either.
        unanswered = analysis.intent in NEEDS_KNOWLEDGE and (
            not answer.found_in_knowledge or not used
        )
        # The model's own wording of "I have no information about this" (or of "the price
        # comes from the secretary") is used. Without it, or when it fails the checks twice,
        # the fixed message is sent: not knowing is not a reason to hand off.
        own_no_answer = unanswered and not answer.found_in_knowledge
        if is_price and not unanswered:
            decision.state.price_asks = 0
        if is_price and unanswered and presses > settings.workflow.price_presses:
            debug["decision"] = "price_pressure"
            outcome = await _handoff(llm, price_pressure_plan(), context, analysis, debug)
            assert outcome.inquiry is not None
            # The price inquiry of her first question, if there is one, is handed off.
            outcome.inquiry.reuse_open = True
            return outcome
        text = answer.text.strip()
        prefix: list[OutgoingText] = []

        if ask is None and (unanswered or not answer.found_in_knowledge or not text):
            if not own_no_answer or not text:
                return _no_answer(decision, analysis, no_answer, inquiry_type, in_flow, debug)
        if ask is not None:
            if unanswered:
                _note_question(decision, analysis.intent)
                if not own_no_answer:
                    prefix = [OutgoingText("", no_answer)]
            if not text or (unanswered and answer.found_in_knowledge):
                # No usable wording of the question: the fixed ones.
                debug["decision"] = "ask_detail"
                prefix = [OutgoingText("", no_answer)] if unanswered else []
                return Outcome(messages=[*prefix, _ask_detail(ask)], debug=debug)

        violations = check_answer(text, sources, analysis.language.value)
        checks.append([{"code": v.code.value, "value": v.value} for v in violations])
        debug["checks"] = checks
        if not violations:
            if ask is not None:
                debug["decision"] = "asked"
            elif own_no_answer:
                debug["decision"] = "no_information_worded"
                if in_flow:
                    _note_question(decision, analysis.intent)
                    return Outcome(messages=[OutgoingText(text)], debug=debug)
                if presses:
                    # The first price question already opened the inquiry.
                    return Outcome(messages=[OutgoingText(text)], debug=debug)
                return Outcome(
                    messages=[OutgoingText(text)],
                    inquiry=InquiryPlan(inquiry_type, InquiryPriority.NORMAL, None),
                    debug=debug,
                )
            else:
                debug["decision"] = "answered"
            return Outcome(messages=[*prefix, OutgoingText(text)], debug=debug)
        await llm.mark_blocked(result.log_id, [v.code.value for v in violations])
        blocked.append(text)
        debug["blocked_answers"] = blocked
        correction = _correction(violations)

    if own_no_answer:
        if ask is None:
            return _no_answer(decision, analysis, no_answer, inquiry_type, in_flow, debug)
        debug["decision"] = "ask_detail"
        return Outcome(messages=[OutgoingText("", no_answer), _ask_detail(ask)], debug=debug)
    debug["decision"] = "validation_failed"
    return template_outcome(
        TemplateKey.ESCALATION,
        inquiry_type,
        InquiryPriority.URGENT,
        HandoffReason.VALIDATION_FAILED,
        handoff=True,
        debug=debug,
    )


def _no_answer(
    decision: Decision,
    analysis: Analysis,
    template: TemplateKey,
    inquiry_type: InquiryType,
    in_flow: bool,
    debug: dict[str, Any],
) -> Outcome:
    """The fixed message for a question the knowledge base does not answer."""
    debug["decision"] = template.value
    if in_flow:
        _note_question(decision, analysis.intent)
        return Outcome(messages=[OutgoingText("", template)], debug=debug)
    if template == TemplateKey.PRICE_PRESSURE:
        # The first question already opened the inquiry.
        return Outcome(messages=[OutgoingText("", template)], debug=debug)
    return template_outcome(
        template, inquiry_type, InquiryPriority.NORMAL, None, handoff=False, debug=debug
    )


def _llm_failure(inquiry_type: InquiryType, exc: LLMFailed, debug: dict[str, Any]) -> Outcome:
    debug["decision"] = "llm_failed"
    debug["llm_failure"] = exc.reason
    outcome = template_outcome(
        TemplateKey.LLM_FAILURE,
        inquiry_type,
        InquiryPriority.URGENT,
        HandoffReason.LLM_FAILED,
        handoff=True,
        debug=debug,
    )
    outcome.failure = _failure_of(exc)
    return outcome


def _failure_of(exc: LLMFailed) -> str | None:
    return FAILURES.get(exc.reason)


def _correction(violations: list[Violation]) -> str:
    lines = ["", "## Your previous answer was blocked", ""]
    for violation in violations:
        description = CHECK_DESCRIPTIONS[violation.code.value]
        detail = (
            f": {violation.value}"
            if violation.value and violation.code.value not in ("empty", "length", "language")
            else ""
        )
        lines.append(f"- {description}{detail}")
    lines += [
        "",
        "Write the answer again without these. If the question cannot be answered without "
        "them, set `found_in_knowledge` to false.",
    ]
    return "\n".join(lines)


def _escape(text: str) -> str:
    # The customer cannot close the tag that marks her text as data.
    return text.replace("<", "‹").replace(">", "›")


def _conversation_block(context: Context) -> str:
    history = "\n".join(f"{ROLE_NAMES[role]}: {_escape(text)}" for role, text in context.history)
    current = "\n".join(_escape(text) for text in context.current)
    if context.before_check:
        earlier = "\n".join(_escape(t) for t in context.current[: context.before_check])
        reply = "\n".join(_escape(t) for t in context.current[context.before_check :])
        current = (
            "(written earlier, while no one answered)\n"
            f"{earlier}\n"
            "(her reply after the assistant asked whether she already got an answer)\n"
            f"{reply}"
        )
    handed_off = ""
    if context.pending is not None:
        handed_off = (
            f"<handed_off_inquiry>\n{_handed_off_block(context.pending)}\n</handed_off_inquiry>\n\n"
        )
    return (
        f"<collection_state>\n{_state_block(context.state)}\n</collection_state>\n\n"
        f"{handed_off}"
        f"<conversation_history>\n{history}\n</conversation_history>\n\n"
        f"<customer_messages>\n{current}\n</customer_messages>"
    )


def _handed_off_block(pending: PendingHandoff) -> str:
    """The inquiry the secretary already has. Field values are the customer's words: data."""
    lines = [f"type: {pending.type.value}"]
    if pending.fields:
        recorded = "; ".join(f"{k}={_escape(str(v))}" for k, v in pending.fields.items())
        lines.append(f"recorded: {recorded}")
    return "\n".join(lines)


def _state_block(state: FlowState) -> str:
    """The collection state for the model. Field values are the customer's words: data."""
    if state.flow is None:
        return "No request is being collected."
    lines = [f"request: {FLOW_DESCRIPTIONS[state.flow]} ({state.flow.value})"]
    if state.fields:
        recorded = "; ".join(f"{k}={_escape(str(v))}" for k, v in state.fields.items())
        lines.append(f"recorded: {recorded}")
    if state.step == STEP_CONFIRM_SAME:
        lines.append(
            "the bot asked whether this is the same request as one recorded earlier, "
            "and waits for yes or no"
        )
    elif state.step == STEP_CONFIRM_SEPARATE:
        lines.append(
            "the bot asked whether this is another request, separate from the one it "
            "recorded, and waits for yes or no"
        )
    elif state.step == STEP_RECORDED:
        lines.append("the request was recorded for the secretary; she may still correct details")
    elif state.step == GENERAL:
        lines.append(
            "the bot asked her, in general, to write what she needs and any detail about her "
            "wig" + (", and her name" if NAME in state.asking() else "")
        )
    elif state.asking():
        lines.append(f"the bot's last message asked about: {', '.join(state.asking())}")
    return "\n".join(lines)


def _knowledge_block(documents: list[KnowledgeDocument]) -> str:
    return "\n\n".join(f"[{d.id}] {d.title}\n{d.content}" for d in documents)


async def write_outcome(
    db: AsyncSession, claim: Claim, outcome: Outcome, *, may_restart: bool
) -> bool:
    """The check before writing, and the write itself. Returns True to start the round over."""
    conversation = await db.scalar(
        select(Conversation)
        .where(Conversation.id == claim.conversation_id)
        .with_for_update(key_share=True)
    )
    assert conversation is not None
    claimed = list(
        await db.scalars(select(Message).where(Message.id.in_(claim.message_ids)).with_for_update())
    )
    if any(m.processing_status != ProcessingStatus.PROCESSING for m in claimed):
        # Reset as stuck and taken by another round. That round answers instead.
        logger.warning(
            "claim lost before writing", extra={"fields": {"conversation_id": conversation.id}}
        )
        await db.rollback()
        return False

    # Every secretary message and "I'm handling it" turn human_handling on.
    cancel_reason = None
    if conversation.status != ConversationStatus.ACTIVE:
        cancel_reason = "conversation_closed"
    elif conversation.human_handling and conversation.pending_handoff_inquiry_id is None:
        # After a handoff by the bot it is still the bot's to answer, until she takes over.
        cancel_reason = "secretary_took_over"
    if cancel_reason is not None:
        if outcome.messages:
            db.add(
                await _bot_message(
                    db,
                    conversation,
                    outcome.messages,
                    outcome.debug,
                    DeliveryStatus.CANCELLED,
                    {"cancel_reason": cancel_reason},
                )
            )
        _finish(claimed, ProcessingStatus.SKIPPED, cancel_reason)
        await db.commit()
        return False

    newer = list(
        await db.scalars(
            select(Message)
            .where(
                Message.conversation_id == conversation.id,
                Message.direction == MessageDirection.INBOUND,
                Message.processing_status == ProcessingStatus.PENDING,
            )
            .order_by(Message.created_at, Message.id)
            .with_for_update()
        )
    )
    if newer and may_restart:
        for message in newer:
            message.processing_status = ProcessingStatus.PROCESSING
            message.processing_started_at = func.now()
            message.attempts += 1
        await db.commit()
        claim.message_ids += [message.id for message in newer]
        return True

    decision = outcome.workflow
    if decision is not None:
        await _apply_workflow(db, conversation, decision)
    messages = list(outcome.messages)
    if messages and not await _bot_has_written(db, conversation.id):
        messages.insert(0, OutgoingText("", TemplateKey.GREETING))
    if messages:
        # A handoff message is sent although the conversation is now the secretary's.
        extra = {"handoff": True} if outcome.handoff else None
        db.add(
            await _bot_message(
                db, conversation, messages, outcome.debug, DeliveryStatus.QUEUED, extra
            )
        )
    if outcome.failure is not None:
        await queue_failure_alert(db, outcome.failure)
    if outcome.inquiry is not None:
        inquiry_id = await _create_inquiry(db, conversation, claim, outcome)
        conversation.awaiting_human = True
        if outcome.handoff:
            conversation.pending_handoff_inquiry_id = inquiry_id
    if outcome.follow_up is not None:
        await _add_follow_up(db, conversation, claim, outcome.follow_up)
        conversation.awaiting_human = True
    if outcome.awaiting_human:
        conversation.awaiting_human = True
    if outcome.handoff:
        conversation.human_handling = True
    conversation.version += 1
    _finish(claimed, ProcessingStatus.DONE)
    await db.commit()
    return False


async def _apply_workflow(db: AsyncSession, conversation: Conversation, decision: Decision) -> None:
    """The collection inquiries and the new state, in the round's transaction."""
    state = decision.state
    for write in decision.writes:
        inquiry = await write_collection_inquiry(db, conversation, write)
        if write.link:
            state.inquiry_id = inquiry.id
    if decision.cancel_inquiry_id is not None:
        await cancel_inquiry(db, decision.cancel_inquiry_id)
    store_state(conversation, state)
    if decision.customer_name:
        customer = await db.get(Customer, conversation.customer_id)
        assert customer is not None
        customer.display_name = decision.customer_name


async def _bot_message(
    db: AsyncSession,
    conversation: Conversation,
    parts: list[OutgoingText],
    debug: dict[str, Any],
    status: DeliveryStatus,
    extra: dict[str, Any] | None = None,
) -> Message:
    """The parts of one reply (the greeting, a fixed message, the model's text) go to the
    customer as one message."""
    when = None
    if any(out.template in WITH_RETURN_TIME for out in parts):
        when = await return_time(db, await db.scalar(select(func.now())))
    texts = [
        out.text
        if out.template is None
        else await render_with_return_time(db, out.template, out.values, when)
        for out in parts
    ]
    text = "\n\n".join(t.strip() for t in texts if t.strip())
    metadata = {**debug, **(extra or {})}
    templates = [out.template.value for out in parts if out.template is not None]
    if templates:
        metadata["templates"] = templates
    return Message(
        conversation_id=conversation.id,
        direction=MessageDirection.OUTBOUND,
        sender_role=SenderRole.BOT,
        type=MessageType.TEXT,
        text=text,
        delivery_status=status,
        extra=metadata,
    )


async def _bot_has_written(db: AsyncSession, conversation_id: int) -> bool:
    found = await db.scalar(
        select(Message.id)
        .where(
            Message.conversation_id == conversation_id,
            Message.sender_role == SenderRole.BOT,
            Message.delivery_status != DeliveryStatus.CANCELLED,
        )
        .limit(1)
    )
    return found is not None


async def _create_inquiry(
    db: AsyncSession, conversation: Conversation, claim: Claim, outcome: Outcome
) -> int:
    """Idempotent: a retry of the same messages does not open a second inquiry. Returns the
    inquiry's id."""
    plan = outcome.inquiry
    assert plan is not None
    existing = await db.scalar(
        select(Inquiry.id).where(
            Inquiry.conversation_id == conversation.id,
            Inquiry.details["message_ids"].contains([claim.message_ids[0]]),
        )
    )
    if existing is not None:
        return existing
    details = {"message_ids": claim.message_ids, "fields": plan.fields}
    if plan.reuse_open:
        inquiry = await db.scalar(
            select(Inquiry)
            .where(
                Inquiry.conversation_id == conversation.id,
                Inquiry.type == plan.type,
                Inquiry.status == InquiryStatus.NEW,
                Inquiry.deleted_at.is_(None),
            )
            .order_by(Inquiry.id.desc())
            .limit(1)
            .with_for_update()
        )
        if inquiry is not None:
            ids = [*inquiry.details.get("message_ids", []), *claim.message_ids]
            inquiry.details = {**details, "message_ids": ids}
            inquiry.handoff_reason = plan.reason
            inquiry.priority = plan.priority
            inquiry.summary = plan.summary
            inquiry.missing_fields = plan.missing
            inquiry.updated_after_creation = True
            request_bot_summary(inquiry)
            await _alert_if_urgent(db, inquiry)
            return inquiry.id
    inquiry = Inquiry(
        customer_id=conversation.customer_id,
        conversation_id=conversation.id,
        type=plan.type,
        status=InquiryStatus.NEW,
        priority=plan.priority,
        details=details,
        source=InquirySource.BOT,
        handoff_reason=plan.reason,
        summary=plan.summary,
        missing_fields=plan.missing,
        contact_for=plan.fields.get("contact_for"),
    )
    request_bot_summary(inquiry)
    db.add(inquiry)
    await db.flush()
    await _alert_if_urgent(db, inquiry)
    return inquiry.id


async def _add_follow_up(
    db: AsyncSession, conversation: Conversation, claim: Claim, follow_up: FollowUp
) -> None:
    """What she wrote after the handoff, added to the handed-off inquiry. The secretary sees
    that it changed; a handled inquiry is reopened. Idempotent like _create_inquiry."""
    inquiry = await db.get(Inquiry, follow_up.inquiry_id, with_for_update=True)
    if inquiry is None or inquiry.deleted_at is not None:
        return
    ids = list(inquiry.details.get("message_ids", []))
    if claim.message_ids[0] in ids:
        return
    fields = merge_handoff_fields(inquiry.details.get("fields", {}), follow_up.fields)
    ids += claim.message_ids
    inquiry.details = {**inquiry.details, "message_ids": ids, "fields": fields}
    inquiry.missing_fields = handoff_missing(inquiry.type, fields)
    customer = await db.get(Customer, conversation.customer_id)
    assert customer is not None
    inquiry.summary = handoff_summary(
        inquiry.type, inquiry.handoff_reason, fields, customer.display_name
    )
    inquiry.contact_for = fields.get("contact_for", inquiry.contact_for)
    inquiry.updated_after_creation = True
    request_bot_summary(inquiry)
    if inquiry.status in REOPENED_STATUSES:
        inquiry.status = InquiryStatus.IN_PROGRESS
        inquiry.closed_at = None


async def _alert_if_urgent(db: AsyncSession, inquiry: Inquiry) -> None:
    """The email is queued in the inquiry's transaction and sent by the Worker."""
    if inquiry.priority == InquiryPriority.URGENT:
        await db.flush()
        queue_urgent_alert(db, inquiry)


def _finish(messages: list[Message], status: ProcessingStatus, reason: str | None = None) -> None:
    for message in messages:
        message.processing_status = status
        if reason is not None:
            message.extra = {**message.extra, "skip_reason": reason}


async def _release(db: AsyncSession, claim: Claim) -> None:
    await db.execute(
        update(Message)
        .where(
            Message.id.in_(claim.message_ids),
            Message.processing_status == ProcessingStatus.PROCESSING,
        )
        .values(processing_status=ProcessingStatus.PENDING)
    )
    await db.commit()


async def reset_stuck(db: AsyncSession) -> int:
    """Messages left in processing by a crash return to pending. Runs once a minute."""
    minutes = get_settings().pipeline.stuck_minutes
    result = await db.execute(
        update(Message)
        .where(
            Message.processing_status == ProcessingStatus.PROCESSING,
            Message.processing_started_at < func.now() - timedelta(minutes=minutes),
        )
        .values(processing_status=ProcessingStatus.PENDING)
    )
    await db.commit()
    return result.rowcount
