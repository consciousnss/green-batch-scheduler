import logging
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select

from app.audit.context import current_actor_id
from app.audit.listeners import install as install_audit
from app.backup import service
from app.backup.models import Backup, Restore
from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.db import session_scope
from app.core.errors import AppError
from app.core.runner import run_in_worker

log = logging.getLogger(__name__)

LOCK_KEY = "backup:lock"
LOCK_TTL_S = 4 * 3600


async def _release_lock() -> None:
    redis = Redis.from_url(get_settings().redis_url)
    try:
        await redis.delete(LOCK_KEY)
    finally:
        await redis.aclose()


async def backup_job(backup_id: int, actor_id: int | None) -> dict[str, Any]:
    install_audit()
    current_actor_id.set(actor_id)
    try:
        async with session_scope() as session:
            record = await session.get(Backup, backup_id)
            assert record is not None
            try:
                done = await service.run_backup(session, record.kind, record=record)
            except AppError as exc:
                return {"state": "failed", "message": exc.message}
            return {"state": "done", "uid": done.uid}
    finally:
        await _release_lock()


async def nightly_job() -> dict[str, Any]:
    """Ночная копия по расписанию; пропускается, если уже идёт другая операция."""
    install_audit()
    redis = Redis.from_url(get_settings().redis_url)
    try:
        if not await redis.set(LOCK_KEY, "1", nx=True, ex=LOCK_TTL_S):
            return {"state": "skipped"}
    finally:
        await redis.aclose()
    try:
        async with session_scope() as session:
            record = Backup(uid=service.pending_uid(), kind="auto", status="running")
            session.add(record)
            await session.flush()
            try:
                done = await service.run_backup(session, "auto", record=record)
            except AppError as exc:
                return {"state": "failed", "message": exc.message}
            return {"state": "done", "uid": done.uid}
    finally:
        await _release_lock()


async def verify_job(backup_id: int, actor_id: int | None) -> dict[str, Any]:
    install_audit()
    current_actor_id.set(actor_id)
    try:
        async with session_scope() as session:
            record = await session.get(Backup, backup_id)
            assert record is not None
            try:
                result = await service.verify_backup(session, record.uid)
            except AppError as exc:
                record.verify_status, record.verify_message = "failed", exc.message
                await session.commit()
                return {"state": "failed", "message": exc.message}
            return {"state": "ok" if result.ok else "failed", "checked": result.checked}
    finally:
        await _release_lock()


async def restore_job(restore_id: int, actor_id: int | None) -> dict[str, Any]:
    install_audit()
    current_actor_id.set(actor_id)
    try:
        async with session_scope() as session:
            record = await session.scalar(select(Restore).where(Restore.id == restore_id))
            assert record is not None
            done = await service.run_restore(session, record)
            return {"state": done.status}
    finally:
        await _release_lock()


@celery_app.task(name="backup.run")  # type: ignore[untyped-decorator]
def run_backup_task(backup_id: int, actor_id: int | None = None) -> dict[str, Any]:
    return run_in_worker(lambda: backup_job(backup_id, actor_id))


@celery_app.task(name="backup.nightly")  # type: ignore[untyped-decorator]
def nightly_backup_task() -> dict[str, Any]:
    return run_in_worker(nightly_job)


@celery_app.task(name="backup.verify")  # type: ignore[untyped-decorator]
def verify_backup_task(backup_id: int, actor_id: int | None = None) -> dict[str, Any]:
    return run_in_worker(lambda: verify_job(backup_id, actor_id))


@celery_app.task(name="backup.restore")  # type: ignore[untyped-decorator]
def restore_backup_task(restore_id: int, actor_id: int | None = None) -> dict[str, Any]:
    return run_in_worker(lambda: restore_job(restore_id, actor_id))
