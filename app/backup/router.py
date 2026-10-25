from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from redis.asyncio import Redis
from sqlalchemy import select

from app.auth.deps import SessionDep, require_role
from app.auth.models import Role, User
from app.backup import service
from app.backup.models import Backup, Restore
from app.backup.tasks import (
    LOCK_KEY,
    LOCK_TTL_S,
    restore_backup_task,
    run_backup_task,
    verify_backup_task,
)
from app.core.config import get_settings
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.redis import get_redis
from app.web.templating import flash, templates

router = APIRouter(prefix="/backups")

AdminDep = Annotated[User, Depends(require_role(Role.ADMIN))]
RedisDep = Annotated[Redis, Depends(get_redis)]


async def _acquire(redis: Redis) -> None:
    if not await redis.set(LOCK_KEY, "1", nx=True, ex=LOCK_TTL_S):
        raise Conflict("Другая операция с копиями ещё выполняется. Дождитесь её завершения.")


async def _dispatch(redis: Redis, start: object) -> str:
    """Запуск задачи; при недоступной очереди блокировка снимается."""
    try:
        return str(start())  # type: ignore[operator]
    except Exception:
        await redis.delete(LOCK_KEY)
        raise AppError("Не удалось поставить задачу в очередь: очередь недоступна.") from None


@router.get("", response_class=HTMLResponse)
async def backup_page(request: Request, session: SessionDep, user: AdminDep) -> Response:
    settings = get_settings()
    backups = (await session.scalars(select(Backup).order_by(Backup.id.desc()).limit(100))).all()
    restores = (await session.scalars(select(Restore).order_by(Restore.id.desc()).limit(20))).all()
    running = any(b.status == "running" for b in backups) or any(
        r.status == "running" for r in restores
    )
    context = {
        "backups": backups,
        "restores": restores,
        "running": running,
        "key_set": bool(settings.backup_key),
        "target": settings.backup_target,
        "keep_chains": settings.backup_keep_chains,
    }
    return templates.TemplateResponse(request, "backup/index.html", context)


@router.post("")
async def backup_create(
    request: Request, session: SessionDep, redis: RedisDep, user: AdminDep
) -> Response:
    form = await request.form()
    kind = str(form.get("kind", ""))
    if kind not in ("full", "incremental"):
        raise ValidationFailed("Выберите вид копии: полная или инкрементальная.")
    if not get_settings().backup_key:
        raise ValidationFailed("Не задан BACKUP_KEY: копии шифруются, ключ обязателен.")
    await _acquire(redis)
    record = Backup(uid=service.pending_uid(), kind=kind, status="running", created_by=user.id)
    session.add(record)
    await session.commit()
    task_id = await _dispatch(redis, lambda: run_backup_task.delay(record.id, user.id).id)
    record.task_id = task_id
    await session.commit()
    flash(request, "Копирование запущено.")
    return RedirectResponse("/backups", status_code=303)


async def _get_backup(session: SessionDep, backup_id: int) -> Backup:
    record = await session.get(Backup, backup_id)
    if record is None:
        raise NotFound("Копия не найдена.")
    return record


@router.post("/{backup_id:int}/verify")
async def backup_verify(
    request: Request, backup_id: int, session: SessionDep, redis: RedisDep, user: AdminDep
) -> Response:
    record = await _get_backup(session, backup_id)
    if record.status != "done":
        raise Conflict("Проверять можно только завершённые копии.")
    await _acquire(redis)
    await _dispatch(redis, lambda: verify_backup_task.delay(record.id, user.id).id)
    flash(request, "Проверка запущена: результат появится в таблице копий.")
    return RedirectResponse("/backups", status_code=303)


@router.post("/{backup_id:int}/restore")
async def backup_restore(
    request: Request, backup_id: int, session: SessionDep, redis: RedisDep, user: AdminDep
) -> Response:
    record = await _get_backup(session, backup_id)
    if record.status != "done":
        raise Conflict("Восстановить можно только завершённую копию.")
    await _acquire(redis)
    restore = Restore(backup_uid=record.uid, status="running", created_by=user.id)
    session.add(restore)
    await session.flush()
    restore.target_dir = str(get_settings().backup_dir / "restore" / str(restore.id))
    restore.target_db = f"restore_{restore.id}"
    await session.commit()
    restore.task_id = await _dispatch(
        redis, lambda: restore_backup_task.delay(restore.id, user.id).id
    )
    await session.commit()
    flash(
        request,
        f"Восстановление запущено: каталог {restore.target_dir}, база {restore.target_db}.",
    )
    return RedirectResponse("/backups", status_code=303)
