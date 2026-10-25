"""Снимки показателей для динамики на дашборде: счётчики, объём, метрики данных, индексы."""

import asyncio
from collections import defaultdict
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.auth.models import User
from app.catalog.models import Dataset, Job, Trace
from app.core.clock import Clock, SystemClock
from app.experiments.models import Experiment, Run
from app.redundancy import service as redundancy
from app.reports.models import Snapshot
from app.toxicity.data_metrics import compute_group_b
from app.toxicity.index import calculate
from app.toxicity.service import load_definitions

#: подписи показателей динамики (порядок = порядок на странице)
LABELS: dict[str, str] = {
    "users": "Пользователи",
    "datasets": "Датасеты",
    "jobs": "Задания",
    "traces": "Трассы",
    "experiments": "Эксперименты",
    "total_bytes": "Объём данных, байт",
    "tox_data": "Токсичность данных",
    "index_data": "Индекс данных",
    "d_dup_share": "Доля дубликатов",
    "d_version_share": "Доля устаревших версий",
    "d_dark_share": "Доля «тёмных» данных",
    "d_nometa_share": "Доля без метаданных",
    "d_anomaly_share": "Доля аномалий",
    "best_index": "Индекс лучшей стратегии",
}


async def _count(session: AsyncSession, column: InstrumentedAttribute[int]) -> int:
    return int(await session.scalar(select(func.count(column))) or 0)


async def collect(session: AsyncSession, clock: Clock) -> dict[str, tuple[float, float | None]]:
    """Показатель → (значение, токсичность или None)."""
    result: dict[str, tuple[float, float | None]] = {
        "users": (await _count(session, User.id), None),
        "datasets": (await _count(session, Dataset.id), None),
        "jobs": (await _count(session, Job.id), None),
        "traces": (await _count(session, Trace.id), None),
        "experiments": (await _count(session, Experiment.id), None),
    }
    report = await redundancy.build_report(session, clock)
    result["total_bytes"] = (report.total_bytes, None)
    if report.dataset_count:
        values = compute_group_b(report.data_stats())
        definitions = await load_definitions(session, "B")
        index = calculate(values, {}, definitions) if definitions else None
        if index is not None:
            result["tox_data"] = (index.toxicity, index.toxicity)
            result["index_data"] = (index.index, index.toxicity)
        for code, value in values.items():
            tox = index.tox_by_metric.get(code) if index else None
            result[code] = (value, tox)
    best = await session.scalar(
        select(func.max(Run.index))
        .join(Experiment, Experiment.id == Run.experiment_id)
        .where(
            Experiment.id
            == select(func.max(Experiment.id)).where(Experiment.status == "done").scalar_subquery()
        )
    )
    if best is not None:
        result["best_index"] = (float(best), 1.0 - float(best))
    return result


async def take_snapshot(session: AsyncSession, clock: Clock | None = None) -> datetime:
    """Записывает снимок; повторный вызов с тем же `ts` обновляет значения, дубликатов нет."""
    clock = clock or SystemClock()
    ts = clock.now()
    values = await collect(session, clock)
    existing = {
        s.metric: s for s in await session.scalars(select(Snapshot).where(Snapshot.ts == ts))
    }
    for metric, (value, tox) in values.items():
        row = existing.get(metric)
        if row is None:
            session.add(Snapshot(ts=ts, metric=metric, value=value, tox=tox))
        else:
            row.value, row.tox = value, tox
    await session.flush()
    return ts


async def load_series(
    session: AsyncSession, metrics: list[str] | None = None, limit: int = 365
) -> dict[str, list[tuple[datetime, float]]]:
    """Ряды по показателям (не более `limit` последних точек каждого), по возрастанию времени."""
    query = select(Snapshot).order_by(Snapshot.ts.desc())
    if metrics is not None:
        query = query.where(Snapshot.metric.in_(metrics))
    series: dict[str, list[tuple[datetime, float]]] = defaultdict(list)
    for row in await session.scalars(query.limit(limit * (len(metrics) if metrics else 20))):
        if len(series[row.metric]) < limit:
            series[row.metric].append((row.ts, row.value))
    return {m: sorted(points) for m, points in series.items()}


async def main() -> None:
    from app.audit.listeners import install
    from app.core.db import session_scope

    install()
    async with session_scope() as session:
        ts = await take_snapshot(session)
        await session.commit()
    print(f"Снимок записан: {ts.isoformat()}")


if __name__ == "__main__":
    asyncio.run(main())
