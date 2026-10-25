"""Сводка для дашборда: JSON-совместимый словарь (кэшируется в Redis)."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.auth.models import User
from app.catalog.models import Dataset, Job, Source, Trace
from app.core.clock import Clock, SystemClock
from app.experiments.models import Experiment, Run
from app.redundancy import service as redundancy
from app.reports.hist import Histogram, age_histogram, histogram, size_histogram
from app.toxicity.data_metrics import compute_group_b
from app.toxicity.harrington import category
from app.toxicity.index import calculate
from app.toxicity.service import load_definitions

RUNTIME_EDGES: tuple[float, ...] = (60, 600, 3600, 6 * 3600, 24 * 3600)
RUNTIME_LABELS: tuple[str, ...] = (
    "< 1 мин",
    "1–10 мин",
    "10 мин – 1 ч",
    "1–6 ч",
    "6–24 ч",
    "≥ 24 ч",
)
PROCS_EDGES: tuple[float, ...] = (2, 5, 17, 65, 257)
PROCS_LABELS: tuple[str, ...] = ("1", "2–4", "5–16", "17–64", "65–256", "> 256")
TOP_OWNERS = 8


def _hist(h: Histogram) -> dict[str, Any]:
    return {"labels": list(h.labels), "counts": list(h.counts)}


async def _count(session: AsyncSession, column: Any, *where: ColumnElement[bool]) -> int:
    return int(await session.scalar(select(func.count(column)).where(*where)) or 0)


async def _groups(
    session: AsyncSession, key: Any, *where: ColumnElement[bool], limit: int | None = None
) -> list[dict[str, Any]]:
    label = func.coalesce(key, "—")
    query = (
        select(
            label.label("k"), func.count(Dataset.id), func.coalesce(func.sum(Dataset.size_bytes), 0)
        )
        .where(Dataset.status == "active", *where)
        .group_by(label)
        .order_by(func.sum(Dataset.size_bytes).desc().nulls_last(), label)
    )
    if limit:
        query = query.limit(limit)
    return [
        {"key": str(k), "count": int(c), "bytes": int(b)}
        for k, c, b in await session.execute(query)
    ]


async def _data_index(session: AsyncSession, clock: Clock) -> dict[str, Any] | None:
    report = await redundancy.build_report(session, clock)
    definitions = await load_definitions(session, "B")
    if not report.dataset_count or not definitions:
        return None
    result = calculate(compute_group_b(report.data_stats()), {}, definitions)
    return {
        "toxicity": result.toxicity,
        "index": result.index,
        "category": result.category,
        "redundant_bytes": report.redundant_bytes,
        "redundant_share": report.redundant_bytes / report.total_bytes if report.total_bytes else 0,
    }


async def _latest_experiment(session: AsyncSession) -> dict[str, Any] | None:
    experiment = await session.scalar(
        select(Experiment)
        .where(Experiment.status == "done")
        .order_by(Experiment.id.desc())
        .limit(1)
    )
    if experiment is None:
        return None
    runs = (
        await session.scalars(
            select(Run)
            .where(Run.experiment_id == experiment.id, Run.index.is_not(None))
            .order_by(Run.id)
        )
    ).all()
    if not runs:
        return None
    best = max(runs, key=lambda r: r.index or 0)
    return {
        "id": experiment.id,
        "name": experiment.name,
        "best": best.strategy,
        "runs": [
            {
                "strategy": r.strategy,
                "index": round(r.index or 0, 4),
                "category": r.category or category(r.toxicity or 0),
            }
            for r in runs
        ],
    }


async def build_summary(
    session: AsyncSession, clock: Clock | None = None, owner: User | None = None
) -> dict[str, Any]:
    """Сводка целиком (`owner=None`) или только по датасетам и заданиям одного владельца."""
    clock = clock or SystemClock()
    now = clock.now()
    ds_where: list[ColumnElement[bool]] = [Dataset.status == "active"]
    job_where: list[ColumnElement[bool]] = []
    if owner is not None:
        ds_where.append(Dataset.owner_id == owner.id)
        job_where.append(Job.owner_id == owner.id)

    rows = (
        await session.execute(
            select(Dataset.size_bytes, Dataset.modified_at, Dataset.created_at).where(*ds_where)
        )
    ).all()
    ages = [
        (now - moment).total_seconds() / 86400
        for _, modified, created in rows
        if (moment := modified or created) is not None
    ]
    jobs = (await session.execute(select(Job.runtime_s, Job.procs).where(*job_where))).all()
    summary: dict[str, Any] = {
        "scope": "owner" if owner else "all",
        "datasets": len(rows),
        "total_bytes": sum(r[0] or 0 for r in rows),
        "jobs": len(jobs),
        "by_category": await _groups(session, Dataset.category, *ds_where),
        "by_type": await _groups(session, Dataset.type, *ds_where),
        "size_hist": _hist(size_histogram(r[0] or 0 for r in rows)),
        "age_hist": _hist(age_histogram(ages)),
        "runtime_hist": _hist(histogram((j[0] for j in jobs), RUNTIME_EDGES, RUNTIME_LABELS)),
        "procs_hist": _hist(histogram((j[1] for j in jobs), PROCS_EDGES, PROCS_LABELS)),
    }
    if owner is not None:
        return summary
    roles = await session.execute(
        select(User.role, func.count(User.id)).where(User.is_active.is_(True)).group_by(User.role)
    )
    summary.update(
        {
            "users_by_role": {str(role.value): int(n) for role, n in roles},
            "sources": await _count(session, Source.id),
            "traces": await _count(session, Trace.id),
            "experiments": await _count(session, Experiment.id),
            "top_owners": await _groups(
                session,
                func.coalesce(Dataset.owner_label, "—"),
                *ds_where,
                limit=TOP_OWNERS,
            ),
            "data_index": await _data_index(session, clock),
            "experiment": await _latest_experiment(session),
        }
    )
    return summary
