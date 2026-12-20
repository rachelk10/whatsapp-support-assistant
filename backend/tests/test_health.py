import asyncio

from sqlalchemy import text

from app import worker
from app.health import record_heartbeat


async def test_down_when_the_worker_never_reported(client):
    response = await client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "down", "database": "ok", "worker": "down"}


async def test_ok_after_a_heartbeat(client, db):
    await record_heartbeat(db)
    await record_heartbeat(db)
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_down_when_the_heartbeat_is_old(client, db):
    await record_heartbeat(db)
    await db.execute(text("UPDATE bot_settings SET updated_at = now() - interval '61 seconds'"))
    await db.commit()
    assert (await client.get("/health")).status_code == 503


async def test_worker_reports_and_stops(client):
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    try:
        async with asyncio.timeout(5):
            while (await client.get("/health")).status_code != 200:  # noqa: ASYNC110
                await asyncio.sleep(0.05)
            stop.set()
            await task
    finally:
        task.cancel()
