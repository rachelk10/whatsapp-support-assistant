"""Worker process. In stage 1 it only reports that it is alive."""

import asyncio
import logging
import signal

from app.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.health import record_heartbeat
from app.logging import setup_logging

logger = logging.getLogger(__name__)


async def run(stop: asyncio.Event) -> None:
    interval = get_settings().worker.heartbeat_seconds
    while not stop.is_set():
        try:
            async with get_sessionmaker()() as db:
                await record_heartbeat(db)
        except Exception:
            # A database outage must not kill the Worker. It tries again next round.
            logger.exception("heartbeat failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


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
