"""The message processing pipeline, run by the Worker.

1. Claim: a conversation whose last customer message is older than the debounce interval.
   Its pending messages move to processing, committed, so that no other round takes them.
2. Pre-checks: blocked customer, rate limit, human handling, repeated failure.
3. Context, analysis (LLM), the server's decision, wording (LLM) and the answer checks.
   No transaction is open while the model works.
4. Check before writing, under the conversation lock: if the secretary took over meanwhile
   the answer is cancelled; if the customer wrote again the round starts over (at most
   max_restarts times). Otherwise the outgoing messages, the inquiry and the state are
   written in one transaction.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.answer_checks import ApprovedSources, Violation, check_answer
from app.bot_hours import is_bot_active
from app.config import get_settings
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
from app.pipeline.decide import (
    NEEDS_KNOWLEDGE,
    Outcome,
    OutgoingText,
    handoff_for,
    inquiry_type_for,
    template_outcome,
)
from app.pipeline.schemas import Analysis, Answer, Intent, Language
from app.prompts import load_prompt
from app.templates import TemplateKey, render

logger = logging.getLogger(__name__)

LANGUAGE_NAMES = {Language.HEBREW: "Hebrew", Language.ENGLISH: "English"}
ROLE_NAMES = {
    SenderRole.CUSTOMER: "customer",
    SenderRole.BOT: "assistant",
    SenderRole.SECRETARY: "secretary",
    SenderRole.SYSTEM: "system",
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


@dataclass
class Context:
    conversation_id: int
    customer_phone: str | None
    history: list[tuple[SenderRole, str]]
    current: list[str]
    customer_texts: list[str]
    knowledge: list[KnowledgeDocument]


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
        .where(latest.c.latest <= now - timedelta(seconds=settings.debounce_seconds), ~busy)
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

    reason = await _skip_reason(db, conversation)
    if reason is not None:
        for message in messages:
            message.processing_status = ProcessingStatus.SKIPPED
            message.extra = {**message.extra, "skip_reason": reason}
        await db.commit()
        return claim

    if any(message.attempts >= settings.max_attempts for message in messages):
        for message in messages:
            message.processing_status = ProcessingStatus.FAILED
        conversation.human_handling = True
        conversation.awaiting_human = True
        conversation.version += 1
        await db.commit()
        # The email alert is added in stage 4.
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


async def _skip_reason(db: AsyncSession, conversation: Conversation) -> str | None:
    """Messages that are saved and wait for the secretary, without processing."""
    customer = await db.get(Customer, conversation.customer_id)
    assert customer is not None
    if customer.is_blocked:
        return "blocked"
    if conversation.human_handling:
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
    return Context(
        conversation_id=conversation.id,
        customer_phone=customer.phone_e164,
        history=history,
        current=[_message_text(m) for m in messages if m.id in claimed],
        customer_texts=[m.text or "" for m in messages if m.sender_role == SenderRole.CUSTOMER],
        knowledge=await load_knowledge(db),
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
        return _llm_failure(InquiryType.OTHER, exc, debug)
    analysis = result.output
    debug["analysis"] = analysis.model_dump(mode="json")

    plan = handoff_for(analysis)
    if plan is not None:
        debug["decision"] = "handoff"
        urgent = plan.priority == InquiryPriority.URGENT
        template = TemplateKey.ESCALATION_URGENT if urgent else TemplateKey.ESCALATION
        return template_outcome(
            template, plan.type, plan.priority, plan.reason, handoff=True, debug=debug
        )
    return await _answer(llm, context, analysis, debug)


async def _answer(
    llm: LLMService, context: Context, analysis: Analysis, debug: dict[str, Any]
) -> Outcome:
    settings = get_settings()
    prompt = load_prompt("answer")
    debug["prompts"][prompt.name] = prompt.version
    inquiry_type = inquiry_type_for(analysis.intent)
    known_ids = {document.id for document in context.knowledge}
    sources = ApprovedSources(
        knowledge="\n".join(
            [settings.business_name] + [f"{d.title}\n{d.content}" for d in context.knowledge]
        ),
        customer_text="\n".join(context.customer_texts),
        customer_phone=context.customer_phone,
    )
    checks: list[list[dict[str, str]]] = []
    blocked: list[str] = []
    correction = ""
    for _ in range(2):
        system = prompt.render(
            business_name=settings.business_name,
            knowledge=_knowledge_block(context.knowledge),
            intent=analysis.intent.value,
            language=LANGUAGE_NAMES.get(analysis.language, "Hebrew"),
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

        if (
            not answer.found_in_knowledge
            or not answer.text.strip()
            or (analysis.intent in NEEDS_KNOWLEDGE and not used)
        ):
            is_price = analysis.intent == Intent.PRICE_QUESTION
            template = TemplateKey.PRICE_RESPONSE if is_price else TemplateKey.NO_INFORMATION
            debug["decision"] = template.value
            return template_outcome(
                template, inquiry_type, InquiryPriority.NORMAL, None, handoff=False, debug=debug
            )

        violations = check_answer(answer.text, sources, analysis.language.value)
        checks.append([{"code": v.code.value, "value": v.value} for v in violations])
        debug["checks"] = checks
        if not violations:
            debug["decision"] = "answered"
            return Outcome(messages=[OutgoingText(answer.text)], debug=debug)
        await llm.mark_blocked(result.log_id, [v.code.value for v in violations])
        blocked.append(answer.text)
        debug["blocked_answers"] = blocked
        correction = _correction(violations)

    debug["decision"] = "validation_failed"
    return template_outcome(
        TemplateKey.ESCALATION,
        inquiry_type,
        InquiryPriority.URGENT,
        HandoffReason.VALIDATION_FAILED,
        handoff=True,
        debug=debug,
    )


def _llm_failure(inquiry_type: InquiryType, exc: LLMFailed, debug: dict[str, Any]) -> Outcome:
    debug["decision"] = "llm_failed"
    debug["llm_failure"] = exc.reason
    return template_outcome(
        TemplateKey.LLM_FAILURE,
        inquiry_type,
        InquiryPriority.URGENT,
        HandoffReason.LLM_FAILED,
        handoff=True,
        debug=debug,
    )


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
    return (
        f"<conversation_history>\n{history}\n</conversation_history>\n\n"
        f"<customer_messages>\n{current}\n</customer_messages>"
    )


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
    elif conversation.human_handling:
        cancel_reason = "secretary_took_over"
    if cancel_reason is not None:
        for out in outcome.messages:
            db.add(
                await _bot_message(
                    db,
                    conversation,
                    out,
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

    if not await _bot_has_written(db, conversation.id):
        greeting = OutgoingText("", TemplateKey.GREETING)
        db.add(await _bot_message(db, conversation, greeting, {}, DeliveryStatus.QUEUED))
    for out in outcome.messages:
        db.add(await _bot_message(db, conversation, out, outcome.debug, DeliveryStatus.QUEUED))
    if outcome.inquiry is not None:
        await _create_inquiry(db, conversation, claim, outcome)
        conversation.awaiting_human = True
    if outcome.handoff:
        conversation.human_handling = True
    conversation.version += 1
    _finish(claimed, ProcessingStatus.DONE)
    await db.commit()
    return False


async def _bot_message(
    db: AsyncSession,
    conversation: Conversation,
    out: OutgoingText,
    debug: dict[str, Any],
    status: DeliveryStatus,
    extra: dict[str, Any] | None = None,
) -> Message:
    text = out.text if out.template is None else await render(db, out.template)
    metadata = {**debug, **(extra or {})}
    if out.template is not None:
        metadata["template"] = out.template.value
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
) -> None:
    """Idempotent: a retry of the same messages does not open a second inquiry."""
    plan = outcome.inquiry
    assert plan is not None
    existing = await db.scalar(
        select(Inquiry.id).where(
            Inquiry.conversation_id == conversation.id,
            Inquiry.details["message_ids"].contains([claim.message_ids[0]]),
        )
    )
    if existing is not None:
        return
    db.add(
        Inquiry(
            customer_id=conversation.customer_id,
            conversation_id=conversation.id,
            type=plan.type,
            status=InquiryStatus.NEW,
            priority=plan.priority,
            details={"message_ids": claim.message_ids},
            source=InquirySource.BOT,
            handoff_reason=plan.reason,
        )
    )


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
