import logging

from app.core.celery_app import celery_app
from app.core.clock import Clock
from app.core.db import session_scope
from app.core.runner import run_in_worker
from app.reports import snapshots

log = logging.getLogger(__name__)


async def snapshot_job(clock: Clock | None = None) -> str:
    async with session_scope() as session:
        ts = await snapshots.take_snapshot(session, clock)
        await session.commit()
    log.info("Снимок показателей записан: %s", ts.isoformat())
    return ts.isoformat()


@celery_app.task(name="reports.snapshot")  # type: ignore[untyped-decorator]
def snapshot_task() -> str:
    return run_in_worker(snapshot_job)
