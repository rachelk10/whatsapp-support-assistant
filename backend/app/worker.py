"""Worker process: processes incoming messages, sends outgoing ones and scans timers.

One process in the first version. No queue or scheduler: it polls the database.
"""

import asyncio
import logging
import signal
import time

from app.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.health import record_heartbeat
from app.llm.service import LLMService, get_provider
from app.logging import setup_logging
from app.outbox import send_next
from app.pipeline.inquiries import create_idle_partials
from app.pipeline.processor import process_next, reset_stuck

logger = logging.getLogger(__name__)

# At most this many items per kind in one poll, so the heartbeat is never starved.
BATCH = 20


async def run(stop: asyncio.Event) -> None:
    settings = get_settings().worker
    sessionmaker = get_sessionmaker()
    llm = LLMService(get_provider(), sessionmaker)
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
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.poll_seconds)
        except TimeoutError:
            pass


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
        reset = await reset_stuck(db)
    if reset:
        logger.warning(
            "messages stuck in processing returned to pending", extra={"fields": {"count": reset}}
        )
    async with get_sessionmaker()() as db:
        partial = await create_idle_partials(db)
    if partial:
        logger.info("partial inquiries saved after idle time", extra={"fields": {"count": partial}})


async def _send_one() -> bool:
    async with get_sessionmaker()() as db:
        return await send_next(db)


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
