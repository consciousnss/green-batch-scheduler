"""Отчёт об избыточности по каталогу датасетов и заданий, решения по дубликатам, привязка входов."""

import asyncio
import zlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.backup import service as backup_service
from app.catalog.models import Dataset, Job, Source
from app.core.clock import Clock, SystemClock
from app.core.config import get_settings
from app.core.errors import NotFound, ValidationFailed
from app.lifecycle import service as lifecycle_service
from app.redundancy.detect import (
    Anomalies,
    DarkItem,
    DatasetRec,
    DuplicateGroup,
    VersionGroup,
    find_anomalies,
    find_dark,
    find_duplicates,
    find_versions,
)
from app.redundancy.models import DuplicateDecision
from app.redundancy.repeats import JobRec, assign_inputs, find_repeats
from app.toxicity.data_metrics import DataStats

JOB_CHUNK = 2000
SAMPLE_BYTES = 1024 * 1024


def to_rec(d: Dataset) -> DatasetRec:
    return DatasetRec(
        d.id,
        d.name,
        d.path,
        d.size_bytes,
        d.sha256,
        d.created_at,
        d.modified_at,
        d.accessed_at,
        d.owner_id is not None or bool(d.owner_label),
        d.category,
        d.status,
    )


@dataclass(frozen=True, slots=True)
class RepeatSummary:
    jobs_with_inputs: int
    jobs_without_command: int  # входы известны, но нет хеша команды: повтор не определить
    repeat_jobs: int
    repeat_core_hours: float
    total_core_hours: float
    top_commands: tuple[tuple[str, int], ...]  # (хеш команды, число повторов)

    @property
    def repeat_share(self) -> float:
        return self.repeat_jobs / self.jobs_with_inputs if self.jobs_with_inputs else 0.0


@dataclass(frozen=True, slots=True)
class Report:
    now: datetime
    dark_days: int
    dataset_count: int
    total_bytes: int
    duplicates: list[DuplicateGroup]
    decisions: dict[str, str]
    versions: list[VersionGroup]
    dark: list[DarkItem]
    anomalies: Anomalies
    repeats: RepeatSummary
    repeat_job_ids: frozenset[int]
    redundant_bytes: int  # объединение: копии дубликатов, устаревшие версии, тёмные данные
    overdue_bytes: int = 0  # просрочены по правилам retention (lifecycle)
    unbacked_bytes: int = 0  # не покрыты последней копией (backup)

    @property
    def duplicate_bytes(self) -> int:
        return sum(g.reclaimable_bytes for g in self.duplicates)

    @property
    def confirmed_bytes(self) -> int:
        return sum(
            g.reclaimable_bytes
            for g in self.duplicates
            if self.decisions.get(g.sha256) == "confirmed"
        )

    @property
    def obsolete_version_bytes(self) -> int:
        return sum(g.obsolete_bytes for g in self.versions)

    @property
    def dark_bytes(self) -> int:
        return sum(d.record.size_bytes for d in self.dark)

    def data_stats(self) -> DataStats:
        return DataStats(
            dataset_count=self.dataset_count,
            total_bytes=self.total_bytes,
            duplicate_bytes=self.duplicate_bytes,
            obsolete_version_bytes=self.obsolete_version_bytes,
            dark_bytes=self.dark_bytes,
            no_metadata_count=len(self.anomalies.no_metadata),
            anomaly_count=self.anomalies.total,
            overdue_bytes=self.overdue_bytes,
            unbacked_bytes=self.unbacked_bytes,
        )


async def load_records(session: AsyncSession) -> list[DatasetRec]:
    rows = await session.scalars(select(Dataset).order_by(Dataset.id))
    return [to_rec(d) for d in rows]


async def used_dataset_ids(session: AsyncSession) -> set[int]:
    rows = await session.scalars(select(func.unnest(Job.input_dataset_ids)).distinct())
    return {int(i) for i in rows}


async def _repeat_summary(
    session: AsyncSession, hash_of: dict[int, str | None]
) -> tuple[RepeatSummary, frozenset[int]]:
    rows = (
        await session.execute(
            select(
                Job.id,
                Job.submit_ts,
                Job.command_hash,
                Job.input_dataset_ids,
                Job.procs,
                Job.runtime_s,
            ).where(func.cardinality(Job.input_dataset_ids) > 0)
        )
    ).all()
    jobs = [JobRec(r.id, r.submit_ts, r.command_hash, tuple(r.input_dataset_ids)) for r in rows]
    repeats = find_repeats(jobs, hash_of)
    core_hours = {r.id: r.procs * r.runtime_s / 3600 for r in rows}
    by_command = Counter(j.command_hash for j in jobs if j.id in repeats and j.command_hash)
    summary = RepeatSummary(
        jobs_with_inputs=len(jobs),
        jobs_without_command=sum(1 for j in jobs if not j.command_hash),
        repeat_jobs=len(repeats),
        repeat_core_hours=sum(core_hours[i] for i in repeats),
        total_core_hours=sum(core_hours.values()),
        top_commands=tuple(by_command.most_common(10)),
    )
    return summary, frozenset(repeats)


async def trace_repeat_ids(session: AsyncSession, trace_id: int) -> frozenset[int] | None:
    """Задания-повторы трассы; None — повторы определить нельзя (нет входов или хешей команд).

    Задания без `command_hash` (в трассе нет идентификатора исполняемого файла) не участвуют.
    """
    rows = (
        await session.execute(
            select(Job.id, Job.submit_ts, Job.command_hash, Job.input_dataset_ids).where(
                Job.trace_id == trace_id,
                Job.command_hash.is_not(None),
                func.cardinality(Job.input_dataset_ids) > 0,
            )
        )
    ).all()
    if not rows:
        return None
    hash_of: dict[int, str | None] = {
        d.id: d.sha256 for d in await session.scalars(select(Dataset))
    }
    jobs = [JobRec(r.id, r.submit_ts, r.command_hash, tuple(r.input_dataset_ids)) for r in rows]
    return frozenset(find_repeats(jobs, hash_of))


async def build_report(
    session: AsyncSession, clock: Clock | None = None, dark_days: int | None = None
) -> Report:
    now = (clock or SystemClock()).now()
    days = dark_days if dark_days is not None else get_settings().dark_data_days
    records = await load_records(session)
    active = [r for r in records if r.active]
    duplicates = find_duplicates(records)
    versions = find_versions(records)
    dark = find_dark(records, now, days, await used_dataset_ids(session))
    anomalies = find_anomalies(records, now)
    hash_of: dict[int, str | None] = {r.id: r.sha256 for r in records}
    repeats, repeat_ids = await _repeat_summary(session, hash_of)
    decisions = {d.sha256: d.status for d in await session.scalars(select(DuplicateDecision))}
    redundant_ids: dict[int, int] = {}
    for g in duplicates:
        redundant_ids.update({c.id: c.size_bytes for c in g.copies})
    for v in versions:
        redundant_ids.update({o.id: o.size_bytes for o in v.outdated})
    redundant_ids.update({d.record.id: d.record.size_bytes for d in dark})
    return Report(
        now=now,
        dark_days=days,
        dataset_count=len(active),
        total_bytes=sum(r.size_bytes for r in active),
        duplicates=duplicates,
        decisions=decisions,
        versions=versions,
        dark=dark,
        anomalies=anomalies,
        repeats=repeats,
        repeat_job_ids=repeat_ids,
        redundant_bytes=sum(redundant_ids.values()),
        overdue_bytes=await lifecycle_service.overdue_bytes(session, now),
        unbacked_bytes=await backup_service.unbacked_bytes(session),
    )


async def decide_duplicates(
    session: AsyncSession, sha256: str, status: str, actor: User, clock: Clock | None = None
) -> DuplicateDecision:
    """Подтверждение или отклонение группы дубликатов; группа должна существовать сейчас."""
    if status not in ("confirmed", "rejected"):
        raise ValidationFailed("Решение должно быть «подтвердить» или «отклонить».")
    if not any(g.sha256 == sha256 for g in find_duplicates(await load_records(session))):
        raise NotFound("Группа дубликатов не найдена: возможно, копии уже удалены.")
    decision = await session.get(DuplicateDecision, sha256)
    now = (clock or SystemClock()).now()
    if decision is None:
        decision = DuplicateDecision(
            sha256=sha256, status=status, decided_by=actor.id, decided_at=now
        )
        session.add(decision)
    else:
        decision.status, decision.decided_by, decision.decided_at = status, actor.id, now
    await session.flush()
    return decision


async def link_inputs(
    session: AsyncSession,
    trace_id: int,
    seed: int,
    repeat_share: float,
    clock: Clock | None = None,
) -> int:
    """Синтетическая привязка входных датасетов к заданиям трассы (допущение, ADR-0011).

    «Тёмные» датасеты в пул входов не попадают: по определению их никто не читает.
    """
    if not 0 <= repeat_share <= 1:
        raise ValidationFailed("Доля заданий с обычными входами должна быть от 0 до 1.")
    now = (clock or SystemClock()).now()
    records = await load_records(session)
    dark_ids = {d.record.id for d in find_dark(records, now, get_settings().dark_data_days)}
    pool = [r.id for r in records if r.active and r.size_bytes > 0 and r.id not in dark_ids]
    if not pool:
        raise ValidationFailed(
            "В каталоге нет датасетов: сначала выполните сканирование источника."
        )
    jobs = (
        await session.execute(select(Job.id, Job.command_hash).where(Job.trace_id == trace_id))
    ).all()
    if not jobs:
        raise NotFound("В трассе нет заданий.")
    assigned = assign_inputs([(j.id, j.command_hash) for j in jobs], pool, seed, repeat_share)
    items = list(assigned.items())
    for start in range(0, len(items), JOB_CHUNK):
        for job_id, inputs in items[start : start + JOB_CHUNK]:
            await session.execute(
                update(Job).where(Job.id == job_id).values(input_dataset_ids=inputs)
            )
    return len(items)


def compress_ratio(samples: Iterable[bytes]) -> float | None:
    """Доля исходного объёма после сжатия zlib (меньше — лучше сжимается); None — нет данных."""
    raw = packed = 0
    for sample in samples:
        if sample:
            raw += len(sample)
            packed += len(zlib.compress(sample, 6))
    return packed / raw if raw else None


def _read_sample(root: Path, rel: str) -> bytes:
    path = (root / rel).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        return b""
    with path.open("rb") as fh:
        return fh.read(SAMPLE_BYTES)


async def sample_compress_ratio(session: AsyncSession, limit: int = 10) -> float | None:
    """Выборочная оценка сжимаемости по самым крупным файлам источников типа fs."""
    from app.inventory import service as inventory

    sources = (await session.scalars(select(Source).where(Source.kind == "fs"))).all()
    samples: list[tuple[Path, str]] = []
    for source in sources:
        root = getattr(inventory.build_connector(source), "root", None)
        if root is None:
            continue
        rows = await session.scalars(
            select(Dataset.path)
            .where(Dataset.source_id == source.id, Dataset.status == "active")
            .order_by(Dataset.size_bytes.desc())
            .limit(limit)
        )
        samples.extend((root, rel) for rel in rows)
    data = await asyncio.to_thread(lambda: [_read_sample(r, p) for r, p in samples[:limit]])
    return compress_ratio(data)
