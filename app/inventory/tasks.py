import logging
from typing import Any

from redis.asyncio import Redis

from app.audit.context import current_actor_id
from app.audit.listeners import install as install_audit
from app.core.celery_app import celery_app
from app.core.clock import SystemClock
from app.core.config import get_settings
from app.core.db import session_scope
from app.core.errors import AppError
from app.core.runner import run_in_worker
from app.inventory import service
from app.inventory.progress import RedisProgress, lock_key
from app.inventory.scan import mark_failed, scan_source

log = logging.getLogger(__name__)


async def run_scan(task_id: str, source_id: int, actor_id: int | None) -> dict[str, Any]:
    install_audit()
    current_actor_id.set(actor_id)
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    progress = RedisProgress(redis, task_id)
    try:
        async with session_scope() as session:
            source = await service.get_source(session, source_id)
            try:
                connector = service.build_connector(source)
            except AppError as exc:
                await mark_failed(session, source, progress, exc.message, SystemClock())
                return {"state": "failed", "message": exc.message}
            result = await scan_source(session, source, connector, progress)
            if result is None:
                return {"state": "failed", "message": source.last_scan_message or ""}
            return {"state": "done", "message": result.message()}
    finally:
        await redis.delete(lock_key(source_id))
        await redis.aclose()


@celery_app.task(bind=True, name="inventory.scan_source")  # type: ignore[untyped-decorator]
def scan_source_task(self: Any, source_id: int, actor_id: int | None = None) -> dict[str, Any]:
    return run_in_worker(lambda: run_scan(str(self.request.id), source_id, actor_id))
