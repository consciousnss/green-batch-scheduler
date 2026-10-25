"""Правила retention и заявки на архивирование и удаление (R12)."""

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import Role, User
from app.backup.models import Backup, BackupFile
from app.catalog.models import Dataset, Source
from app.core.clock import Clock, SystemClock
from app.core.config import Settings, get_settings
from app.core.crypto import Crypto, get_crypto
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.inventory.fs import sha256_file
from app.inventory.service import resolve_fs_path
from app.lifecycle.models import OPEN_STATUSES, DeletionRequest, RetentionRule
from app.lifecycle.rules import Candidate, Rule, find_expired

ACTIONS = {"archive": "архивировать", "delete": "удалить"}
MAX_KEEP_DAYS = 36500


# --- Правила ---------------------------------------------------------------------


async def list_rules(session: AsyncSession) -> list[RetentionRule]:
    return list(await session.scalars(select(RetentionRule).order_by(RetentionRule.category)))


async def create_rule(session: AsyncSession, form: dict[str, str], actor: User) -> RetentionRule:
    category = form.get("category", "").strip()
    action = form.get("action", "").strip()
    try:
        keep_days = int(form.get("keep_days", "").strip())
    except ValueError:
        raise ValidationFailed("Срок хранения должен быть целым числом дней.") from None
    if not category or len(category) > 64:
        raise ValidationFailed("Категория: от 1 до 64 символов.")
    if not 1 <= keep_days <= MAX_KEEP_DAYS:
        raise ValidationFailed(f"Срок хранения: от 1 до {MAX_KEEP_DAYS} дней.")
    if action not in ACTIONS:
        raise ValidationFailed("Действие по истечении срока: архивировать или удалить.")
    if await session.scalar(select(RetentionRule).where(RetentionRule.category == category)):
        raise Conflict(
            f"Для категории «{category}» правило уже есть: удалите его и создайте новое."
        )
    rule = RetentionRule(category=category, keep_days=keep_days, action=action, created_by=actor.id)
    session.add(rule)
    await session.flush()
    return rule


async def delete_rule(session: AsyncSession, rule_id: int) -> None:
    rule = await session.get(RetentionRule, rule_id)
    if rule is None:
        raise NotFound("Правило не найдено.")
    await session.delete(rule)
    await session.flush()


async def overdue_bytes(session: AsyncSession, now: datetime) -> int:
    """Объём активных датасетов, срок хранения которых по правилу их категории истёк."""
    rules = {
        r.category: Rule(r.id, r.category, r.keep_days, r.action) for r in await list_rules(session)
    }
    if not rules:
        return 0
    rows = (
        await session.execute(
            select(
                Dataset.id,
                Dataset.category,
                Dataset.modified_at,
                Dataset.created_at,
                Dataset.size_bytes,
            ).where(Dataset.status == "active", Dataset.category.in_(rules))
        )
    ).all()
    sizes = {r.id: r.size_bytes or 0 for r in rows}
    candidates = [Candidate(r.id, r.category, r.modified_at, r.created_at) for r in rows]
    return sum(sizes[m.dataset_id] for m in find_expired(candidates, rules, now))


@dataclass(frozen=True, slots=True)
class Evaluation:
    archived: int
    requested: int


async def _open_dataset_ids(session: AsyncSession) -> set[int]:
    rows = await session.scalars(
        select(DeletionRequest.dataset_id).where(
            DeletionRequest.status.in_(OPEN_STATUSES), DeletionRequest.dataset_id.is_not(None)
        )
    )
    return {int(i) for i in rows if i is not None}


async def evaluate_rules(session: AsyncSession, clock: Clock | None = None) -> Evaluation:
    """Применяет правила: `archive` — сразу переводит датасет в архив, `delete` — создаёт заявку.

    Физически ничего не удаляется: удаление выполняет только администратор по подтверждённой заявке.
    """
    now = (clock or SystemClock()).now()
    rules = {r.category: r for r in await list_rules(session)}
    if not rules:
        return Evaluation(0, 0)
    datasets = {
        d.id: d
        for d in await session.scalars(
            select(Dataset).where(Dataset.status == "active", Dataset.category.in_(rules))
        )
    }
    pending = await _open_dataset_ids(session)
    candidates = [
        Candidate(d.id, d.category, d.modified_at, d.created_at) for d in datasets.values()
    ]
    plain = {c: Rule(r.id, r.category, r.keep_days, r.action) for c, r in rules.items()}
    archived = requested = 0
    for match in find_expired(candidates, plain, now):
        dataset = datasets[match.dataset_id]
        if match.rule.action == "archive":
            dataset.status = "archived"
            archived += 1
        elif dataset.id not in pending:
            session.add(
                DeletionRequest(
                    dataset_id=dataset.id,
                    dataset_name=dataset.name,
                    dataset_path=dataset.path,
                    action="delete",
                    reason=(
                        f"Срок хранения {match.rule.keep_days} дн. истёк (возраст "
                        f"{match.age_days} дн., категория «{match.rule.category}»)."
                    ),
                    rule_id=match.rule.id,
                    created_at=now,
                )
            )
            requested += 1
    await session.flush()
    return Evaluation(archived, requested)


# --- Заявки ----------------------------------------------------------------------


async def list_requests(
    session: AsyncSession, user: User, limit: int = 200
) -> list[DeletionRequest]:
    query = select(DeletionRequest).order_by(DeletionRequest.id.desc()).limit(limit)
    if user.role == Role.OWNER:
        query = query.where(DeletionRequest.requested_by == user.id)
    return list(await session.scalars(query))


async def create_request(
    session: AsyncSession,
    user: User,
    dataset_id: int,
    action: str,
    reason: str,
    clock: Clock | None = None,
) -> DeletionRequest:
    if user.role not in (Role.OWNER, Role.PLANNER):
        raise Forbidden("Заявки создают владельцы данных и инженеры планирования.")
    if action not in ACTIONS:
        raise ValidationFailed("Действие: архивировать или удалить.")
    reason = reason.strip()
    if len(reason) > 1000:
        raise ValidationFailed("Причина: не длиннее 1000 символов.")
    dataset = await session.get(Dataset, dataset_id)
    # чужой датасет для владельца неотличим от несуществующего
    if dataset is None or (user.role == Role.OWNER and dataset.owner_id != user.id):
        raise NotFound("Датасет не найден.")
    if dataset.status != "active":
        raise Conflict("Заявку можно подать только на активный датасет.")
    if dataset_id in await _open_dataset_ids(session):
        raise Conflict("По этому датасету уже есть незавершённая заявка.")
    request = DeletionRequest(
        dataset_id=dataset.id,
        dataset_name=dataset.name,
        dataset_path=dataset.path,
        action=action,
        reason=reason or None,
        requested_by=user.id,
        created_at=(clock or SystemClock()).now(),
    )
    session.add(request)
    await session.flush()
    return request


async def _get_request(session: AsyncSession, request_id: int) -> DeletionRequest:
    request = await session.get(DeletionRequest, request_id)
    if request is None:
        raise NotFound("Заявка не найдена.")
    return request


async def decide(
    session: AsyncSession, user: User, request_id: int, approve: bool, clock: Clock | None = None
) -> DeletionRequest:
    """Подтверждение или отклонение; автор заявки не может подтверждать её сам."""
    if user.role not in (Role.PLANNER, Role.ADMIN):
        raise Forbidden("Подтверждать заявки могут инженер планирования и администратор.")
    request = await _get_request(session, request_id)
    if request.status != "requested":
        raise Conflict("Решение по заявке уже принято.")
    if request.requested_by == user.id:
        raise Forbidden("Автор заявки не может подтверждать её сам: нужен другой сотрудник.")
    request.status = "approved" if approve else "rejected"
    request.decided_by = user.id
    request.decided_at = (clock or SystemClock()).now()
    await session.flush()
    return request


async def is_backed_up(session: AsyncSession, rel_path: str, sha256: str) -> bool:
    """Есть ли файл с таким хешем в состоянии последней завершённой цепочки копий."""
    backup = await session.scalar(
        select(Backup).where(Backup.status == "done").order_by(Backup.id.desc()).limit(1)
    )
    key = f"datasets/{rel_path}"
    seen: set[str] = set()
    while backup is not None and backup.uid not in seen:
        seen.add(backup.uid)
        entry = await session.scalar(
            select(BackupFile).where(BackupFile.backup_id == backup.id, BackupFile.path == key)
        )
        if entry is not None:
            return entry.state != "deleted" and entry.sha256 == sha256
        backup = (
            await session.scalar(select(Backup).where(Backup.uid == backup.parent_uid))
            if backup.parent_uid
            else None
        )
    return False


def _source_root(source: Source, crypto: Crypto) -> Path:
    if source.kind != "fs":
        raise ValidationFailed(
            "Удаление объектов S3 из системы не поддерживается: используйте архивирование."
        )
    return resolve_fs_path(crypto.decrypt_json(source.params_encrypted)["path"])


def _remove_file(root: Path, rel: str) -> tuple[Path, str | None]:
    """Путь внутри каталога источника и SHA-256 текущего файла (None — файла уже нет)."""
    path = (root / rel).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValidationFailed("Путь датасета выходит за пределы каталога источника.")
    return path, sha256_file(path) if path.is_file() else None


async def execute(
    session: AsyncSession,
    user: User,
    request_id: int,
    clock: Clock | None = None,
    settings: Settings | None = None,
    crypto: Crypto | None = None,
) -> DeletionRequest:
    """Исполнение подтверждённой заявки (только администратор)."""
    settings = settings or get_settings()
    now = (clock or SystemClock()).now()
    if user.role != Role.ADMIN:
        raise Forbidden("Исполнять заявки может только администратор хранилища.")
    request = await _get_request(session, request_id)
    if request.status != "approved":
        raise Conflict("Исполнить можно только подтверждённую заявку.")
    dataset = await session.get(Dataset, request.dataset_id) if request.dataset_id else None
    if dataset is None:
        raise NotFound("Датасет уже удалён из каталога.")
    message: str | None = None
    if request.action == "delete":
        source = await session.get(Source, dataset.source_id) if dataset.source_id else None
        if source is None:
            raise ValidationFailed("У датасета нет источника: удалять нечего.")
        root = _source_root(source, crypto or get_crypto())
        path, actual = await asyncio.to_thread(_remove_file, root, dataset.path)
        if actual is not None:
            if settings.delete_requires_backup:
                rel = path.relative_to(settings.datasets_dir.resolve()).as_posix()
                if not await is_backed_up(session, rel, actual):
                    raise Conflict(
                        "Файла нет в последней завершённой резервной копии (или он изменился "
                        "после неё). Создайте копию и повторите исполнение."
                    )
            await asyncio.to_thread(path.unlink)
        else:
            message = "Файл уже отсутствовал в хранилище."
        dataset.status = "deleted"
    else:
        dataset.status = "archived"
    request.status = "executed"
    request.executed_by, request.executed_at, request.message = user.id, now, message
    await session.flush()
    return request
