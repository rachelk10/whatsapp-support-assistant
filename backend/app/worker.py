"""Worker process: processes incoming messages, sends outgoing messages and email alerts,
scans timers (bot state changes, stuck messages, idle collections, human handling after a
quiet week, the daily summary), and writes the model's summaries of inquiries.

One process in the first version. No queue or scheduler: it polls the database.
"""

import asyncio
import logging
import signal
import time

from sqlalchemy import func, select

from app.bot_hours import current_period
from app.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.health import record_heartbeat
from app.inbox import release_idle_handling
from app.llm.service import LLMService, get_provider
from app.logging import setup_logging
from app.mailer import get_email_sender
from app.notifications import schedule_daily_summary, send_next_notification
from app.outbox import send_next
from app.pipeline.bot_summary import summarize_next
from app.pipeline.inquiries import create_idle_partials
from app.pipeline.processor import process_next, reset_stuck

logger = logging.getLogger(__name__)

# At most this many items per kind in one poll, so the heartbeat is never starved.
BATCH = 20


async def run(stop: asyncio.Event) -> None:
    sessionmaker = get_sessionmaker()
    llm = LLMService(get_provider(), sessionmaker)
    # Summaries run beside the main loop, in the same process, so that a model call for a
    # summary never delays a customer's answer.
    await asyncio.gather(_main_loop(stop, llm), _summary_loop(stop, llm))


async def _main_loop(stop: asyncio.Event, llm: LLMService) -> None:
    settings = get_settings().worker
    next_heartbeat = next_scan = 0.0
    while not stop.is_set():
        now = time.monotonic()
        if now >= next_heartbeat:
            next_heartbeat = now + settings.heartbeat_seconds
            await _guard("heartbeat", _heartbeat())
        if now >= next_scan:
            next_scan = now + settings.timer_scan_seconds
            await _guard("timer scan", _scan_timers())
        await _guard("processing", _repeat(lambda: process_next(llm)))
        await _guard("sending", _repeat(_send_one))
        await _guard("email alerts", _repeat(_send_notification))
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.poll_seconds)
        except TimeoutError:
            pass


async def _summary_loop(stop: asyncio.Event, llm: LLMService) -> None:
    poll = get_settings().worker.poll_seconds
    while not stop.is_set():
        await _guard("inquiry summaries", _repeat(lambda: _summarize_one(llm)))
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll)
        except TimeoutError:
            pass


async def _summarize_one(llm: LLMService) -> bool:
    async with get_sessionmaker()() as db:
        return await summarize_next(db, llm)


async def _guard(name: str, task) -> None:
    # A database outage must not kill the Worker. It tries again next round.
    try:
        await task
    except Exception:
        logger.exception(f"{name} failed")


async def _repeat(step) -> None:
    for _ in range(BATCH):
        if not await step():
            return


async def _heartbeat() -> None:
    async with get_sessionmaker()() as db:
        await record_heartbeat(db)


async def _scan_timers() -> None:
    async with get_sessionmaker()() as db:
        # Notices a change of bot state even when no message comes in.
        await current_period(db, await db.scalar(select(func.now())))
        await db.commit()
    async with get_sessionmaker()() as db:
        reset = await reset_stuck(db)
    if reset:
        logger.warning(
            "messages stuck in processing returned to pending", extra={"fields": {"count": reset}}
        )
    async with get_sessionmaker()() as db:
        partial = await create_idle_partials(db)
    if partial:
        logger.info("partial inquiries saved after idle time", extra={"fields": {"count": partial}})
    async with get_sessionmaker()() as db:
        released = await release_idle_handling(db)
    if released:
        logger.info(
            "human handling ended after a quiet week", extra={"fields": {"count": released}}
        )
    async with get_sessionmaker()() as db:
        if await schedule_daily_summary(db):
            logger.info("daily summary queued")


async def _send_one() -> bool:
    async with get_sessionmaker()() as db:
        return await send_next(db)


async def _send_notification() -> bool:
    async with get_sessionmaker()() as db:
        return await send_next_notification(db, get_email_sender())


async def main() -> None:
    setup_logging()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    logger.info("worker started")
    await run(stop)
    await get_engine().dispose()
    logger.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
