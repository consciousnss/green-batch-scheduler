import logging
from typing import Any

from redis.asyncio import Redis

from app.audit.context import current_actor_id
from app.audit.listeners import install as install_audit
from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.db import session_scope
from app.core.runner import run_in_worker
from app.experiments import service
from app.inventory.progress import RedisProgress

log = logging.getLogger(__name__)


def progress_key(experiment_id: int) -> str:
    return f"run:{experiment_id}:progress"


def lock_key(experiment_id: int) -> str:
    return f"run:lock:{experiment_id}"


async def run_experiment_job(experiment_id: int, actor_id: int | None) -> dict[str, Any]:
    install_audit()
    current_actor_id.set(actor_id)
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    progress = RedisProgress(redis, str(experiment_id), key=progress_key(experiment_id))
    try:
        async with session_scope() as session:
            await service.execute(session, experiment_id, progress.update)
        return {"state": "done"}
    finally:
        await redis.delete(lock_key(experiment_id))
        await redis.aclose()


@celery_app.task(name="experiments.run")  # type: ignore[untyped-decorator]
def run_experiment_task(experiment_id: int, actor_id: int | None = None) -> dict[str, Any]:
    return run_in_worker(lambda: run_experiment_job(experiment_id, actor_id))
