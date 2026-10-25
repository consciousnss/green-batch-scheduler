import logging
from typing import Any

from app.audit.listeners import install as install_audit
from app.core.celery_app import celery_app
from app.core.clock import Clock
from app.core.db import session_scope
from app.core.runner import run_in_worker
from app.lifecycle import service

log = logging.getLogger(__name__)


async def evaluate_job(clock: Clock | None = None) -> dict[str, Any]:
    install_audit()
    async with session_scope() as session:
        result = await service.evaluate_rules(session, clock)
        await session.commit()
    log.info("Retention: в архив %s, заявок %s", result.archived, result.requested)
    return {"archived": result.archived, "requested": result.requested}


@celery_app.task(name="lifecycle.evaluate")  # type: ignore[untyped-decorator]
def evaluate_task() -> dict[str, Any]:
    return run_in_worker(evaluate_job)
