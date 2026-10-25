"""Сканирование источника: обновление таблицы датасетов и статуса источника."""

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.models import Dataset, Source
from app.core.clock import Clock, SystemClock
from app.core.errors import AppError
from app.inventory.base import ObjectMeta, SourceConnector
from app.inventory.progress import ProgressSink

log = logging.getLogger(__name__)

BATCH = 500
UPDATE_COLUMNS = (
    "name",
    "type",
    "size_bytes",
    "owner_label",
    "created_at",
    "modified_at",
    "accessed_at",
    "sha256",
    "status",
)


@dataclass
class ScanResult:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    missing: int = 0
    hash_changed: int = 0

    @property
    def total(self) -> int:
        return self.added + self.updated + self.unchanged

    def message(self) -> str:
        text = (
            f"Найдено объектов: {self.total} (новых: {self.added}, изменённых: {self.updated}, "
            f"без изменений: {self.unchanged}); не найдено при повторном скане: {self.missing}."
        )
        if self.hash_changed:
            text += f" Изменился хеш у {self.hash_changed} объектов."
        return text


def _row(source_id: int, meta: ObjectMeta) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "path": meta.path,
        "name": meta.name[:255],
        "type": (meta.type or None) and meta.type[:32],
        "category": meta.category,
        "size_bytes": meta.size,
        "owner_label": meta.owner,
        "created_at": meta.ctime,
        "modified_at": meta.mtime,
        "accessed_at": meta.atime,
        "sha256": meta.sha256,
        "status": "active",
    }


async def _flush_batch(session: AsyncSession, batch: list[dict[str, Any]]) -> None:
    stmt = pg_insert(Dataset).values(batch)
    stmt = stmt.on_conflict_do_update(
        index_elements=["source_id", "path"],
        set_={col: getattr(stmt.excluded, col) for col in UPDATE_COLUMNS},
    )
    await session.execute(stmt)


async def mark_failed(
    session: AsyncSession, source: Source, progress: ProgressSink, message: str, clock: Clock
) -> None:
    await session.rollback()
    source.last_scan_at = clock.now()
    source.last_scan_status = "failed"
    source.last_scan_message = message
    await session.commit()
    await progress.update("failed", 0, None, message)


async def scan_source(
    session: AsyncSession,
    source: Source,
    connector: SourceConnector,
    progress: ProgressSink,
    clock: Clock | None = None,
) -> ScanResult | None:
    """Возвращает результат или None, если сканирование не удалось (статус записан в источник)."""
    clock = clock or SystemClock()
    source.last_scan_status = "running"
    source.last_scan_message = None
    await session.commit()
    await progress.update("running", 0, None, "Подключение к источнику…")
    try:
        connector.test_connection()
        total = connector.count()
        rows = await session.execute(
            select(Dataset.path, Dataset.sha256, Dataset.size_bytes, Dataset.status).where(
                Dataset.source_id == source.id
            )
        )
        existing = {path: (sha, size, status) for path, sha, size, status in rows}
        result = ScanResult()
        seen: set[str] = set()
        batch: list[dict[str, Any]] = []
        done = 0
        for meta in connector.scan():
            seen.add(meta.path)
            old = existing.get(meta.path)
            if old is None:
                result.added += 1
            elif old == (meta.sha256, meta.size, "active"):
                result.unchanged += 1
            else:
                result.updated += 1
                if old[0] and meta.sha256 and old[0] != meta.sha256:
                    result.hash_changed += 1
            batch.append(_row(source.id, meta))
            done += 1
            if len(batch) >= BATCH:
                await _flush_batch(session, batch)
                batch.clear()
                await progress.update("running", done, total, "Сканирование…")
        if batch:
            await _flush_batch(session, batch)
        gone = [
            p for p, (_, _, status) in existing.items() if p not in seen and status != "missing"
        ]
        for start in range(0, len(gone), BATCH):
            await session.execute(
                update(Dataset)
                .where(
                    Dataset.source_id == source.id, Dataset.path.in_(gone[start : start + BATCH])
                )
                .values(status="missing")
            )
        result.missing = len(gone)
        source.last_scan_at = clock.now()
        source.last_scan_status = "ok"
        source.last_scan_message = result.message()
        await session.commit()
    except AppError as exc:
        await mark_failed(session, source, progress, exc.message, clock)
        return None
    except Exception:
        log.exception("Ошибка сканирования источника %s", source.id)
        await mark_failed(
            session,
            source,
            progress,
            "Непредвиденная ошибка при сканировании. Подробности — в журнале сервера.",
            clock,
        )
        return None
    await progress.update("done", done, total or done, result.message())
    return result
