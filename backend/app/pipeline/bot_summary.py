"""The model's own summary of an inquiry, for the secretary.

The server marks an inquiry when it is created or changes (bot_summary_due_at, in the same
transaction). The Worker writes the summary a few seconds later, outside the customer's
round, so she does not wait for it. The summary built from the recorded details stays on
the inquiry: it is shown until the model's summary is written, and instead of it when the
model fails, and it is what the urgent email holds.
"""

import logging
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm.service import LLMFailed, LLMService
from app.models import Inquiry, Message
from app.models.enums import DeliveryStatus, MessageType, SenderRole
from app.pipeline.inquiries import field_lines, labels
from app.pipeline.schemas import InquirySummary
from app.prompts import load_prompt

logger = logging.getLogger(__name__)

ROLES = {
    SenderRole.CUSTOMER: "customer",
    SenderRole.BOT: "assistant",
    SenderRole.SECRETARY: "secretary",
}


async def summarize_next(db: AsyncSession, llm: LLMService) -> bool:
    """Write the summary of one inquiry that is due. False when none is due."""
    settings = get_settings().workflow
    now = await db.scalar(select(func.now()))
    inquiry = await db.scalar(
        select(Inquiry)
        .where(
            Inquiry.bot_summary_due_at.is_not(None),
            Inquiry.bot_summary_due_at
            <= now - timedelta(seconds=settings.bot_summary_delay_seconds),
            Inquiry.deleted_at.is_(None),
        )
        .order_by(Inquiry.bot_summary_due_at, Inquiry.id)
        .limit(1)
    )
    if inquiry is None:
        return False
    due = inquiry.bot_summary_due_at
    inquiry_id = inquiry.id
    conversation_id = inquiry.conversation_id
    user = await _inquiry_block(db, inquiry)
    # No row lock is held while the model works, so the pipeline is never blocked by it.
    await db.rollback()

    text: str | None = None
    if user is not None:
        prompt = load_prompt("inquiry_summary")
        try:
            result = await llm.call(
                purpose="inquiry_summary",
                prompt=prompt,
                system=prompt.render(business_name=get_settings().business_name),
                user=user,
                schema=InquirySummary,
                conversation_id=conversation_id,
            )
            text = _clean(result.output.text, settings.bot_summary_characters)
        except LLMFailed as exc:
            # The structured summary is shown instead; no retry loop.
            fields = {"inquiry_id": inquiry_id, "reason": exc.reason}
            logger.warning("inquiry summary failed", extra={"fields": fields})

    # Written only if the inquiry did not change meanwhile: a newer change asks again.
    await db.execute(
        update(Inquiry)
        .where(Inquiry.id == inquiry_id, Inquiry.bot_summary_due_at == due)
        .values(bot_summary=text, bot_summary_due_at=None)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return True


def _clean(text: str, limit: int) -> str | None:
    lines = [line.strip() for line in text.strip().splitlines()]
    text = "\n".join(line for line in lines if line)
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _escape(text: str) -> str:
    # The customer cannot close the tag that marks her text as data.
    return text.replace("<", "‹").replace(">", "›")


async def _inquiry_block(db: AsyncSession, inquiry: Inquiry) -> str | None:
    """The inquiry and the conversation, as data for the model. None without a conversation."""
    if inquiry.conversation_id is None:
        return None
    count = get_settings().workflow.bot_summary_messages
    messages = list(
        await db.scalars(
            select(Message)
            .where(
                Message.conversation_id == inquiry.conversation_id,
                Message.sender_role.in_(list(ROLES)),
                Message.delivery_status.is_distinct_from(DeliveryStatus.CANCELLED),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(count)
        )
    )
    if not any(m.sender_role == SenderRole.CUSTOMER for m in messages):
        return None
    words = labels()
    lines = [f"type: {words['types'].get(inquiry.type.value, inquiry.type.value)}"]
    if inquiry.handoff_reason is not None:
        reason = inquiry.handoff_reason.value
        lines.append(f"passed on because: {words['reasons'].get(reason, reason)}")
    if not inquiry.is_complete:
        lines.append("the details were not all collected")
    recorded = field_lines(inquiry.details.get("fields", {}))
    if recorded:
        lines.append("recorded details: " + "; ".join(_escape(line) for line in recorded))
    conversation = "\n".join(
        f"{ROLES[m.sender_role]}: {_escape(_text(m))}" for m in reversed(messages)
    )
    inquiry_lines = "\n".join(lines)
    return (
        f"<inquiry>\n{inquiry_lines}\n</inquiry>\n\n<conversation>\n{conversation}\n</conversation>"
    )


def _text(message: Message) -> str:
    if message.type == MessageType.TEXT:
        return message.text or ""
    return f"[{message.type.value}]"
