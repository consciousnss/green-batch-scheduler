"""Таблицы отчётов аудитора: заголовки и строки для CSV и печатной версии."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AccessLog, ChangeLog
from app.catalog.models import Dataset
from app.experiments.models import Experiment, Run, RunMetric
from app.redundancy import service as redundancy
from app.reports import snapshots
from app.reports.models import Snapshot

#: верхняя граница строк журнала в одной выгрузке (последние записи)
LOG_LIMIT = 50_000

Row = tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class Table:
    title: str
    headers: tuple[str, ...]
    rows: list[Row]


async def datasets_table(session: AsyncSession) -> Table:
    rows = await session.scalars(select(Dataset).order_by(Dataset.id))
    return Table(
        "Инвентаризация датасетов",
        (
            "ID",
            "Название",
            "Путь",
            "Тип",
            "Категория",
            "Размер, байт",
            "Владелец",
            "Создан",
            "Изменён",
            "Последнее чтение",
            "SHA-256",
            "Статус",
        ),
        [
            (
                d.id,
                d.name,
                d.path,
                d.type,
                d.category,
                d.size_bytes,
                d.owner_label,
                d.created_at,
                d.modified_at,
                d.accessed_at,
                d.sha256,
                d.status,
            )
            for d in rows
        ],
    )


async def changes_table(session: AsyncSession) -> Table:
    rows = await session.scalars(select(ChangeLog).order_by(ChangeLog.id.desc()).limit(LOG_LIMIT))
    return Table(
        "Журнал изменений",
        ("ID", "Время", "Пользователь (id)", "Объект", "ID объекта", "Действие", "Изменения"),
        [(c.id, c.ts, c.user_id, c.entity, c.entity_id, c.action, str(c.diff)) for c in rows],
    )


async def access_table(session: AsyncSession) -> Table:
    rows = await session.scalars(select(AccessLog).order_by(AccessLog.id.desc()).limit(LOG_LIMIT))
    return Table(
        "Журнал доступа",
        ("ID", "Время", "Пользователь (id)", "Метод", "Маршрут", "Код ответа"),
        [(a.id, a.ts, a.user_id, a.method, a.route, a.status) for a in rows],
    )


async def experiments_table(session: AsyncSession) -> Table:
    rows = (
        await session.execute(
            select(Experiment, Run)
            .join(Run, Run.experiment_id == Experiment.id)
            .where(Experiment.status == "done")
            .order_by(Experiment.id, Run.id)
        )
    ).all()
    metrics: dict[int, dict[str, float]] = {}
    for m in await session.scalars(select(RunMetric)):
        metrics.setdefault(m.run_id, {})[m.metric] = m.value
    return Table(
        "Результаты экспериментов",
        (
            "Эксперимент",
            "Название",
            "Стратегия",
            "Индекс",
            "Токсичность",
            "Категория",
            "Энергия, кВт·ч",
            "Стоимость, руб",
            "CO₂, кг",
        ),
        [
            (
                e.id,
                e.name,
                r.strategy,
                r.index,
                r.toxicity,
                r.category,
                metrics.get(r.id, {}).get("c_energy"),
                metrics.get(r.id, {}).get("c_cost"),
                metrics.get(r.id, {}).get("c_co2"),
            )
            for e, r in rows
        ],
    )


async def redundancy_table(session: AsyncSession) -> Table:
    report = await redundancy.build_report(session)
    rows: list[Row] = []
    for g in report.duplicates:
        rows.extend(
            ("дубликат", g.sha256[:12], c.path, c.size_bytes, report.decisions.get(g.sha256))
            for c in g.copies
        )
    for v in report.versions:
        rows.extend(
            ("устаревшая версия", v.latest.path, o.path, o.size_bytes, None) for o in v.outdated
        )
    rows.extend(
        ("тёмные данные", None, d.record.path, d.record.size_bytes, None) for d in report.dark
    )
    return Table(
        "Кандидаты на удаление или архивацию",
        ("Вид", "Группа", "Путь", "Размер, байт", "Решение"),
        rows,
    )


async def snapshots_table(session: AsyncSession) -> Table:
    rows = await session.scalars(select(Snapshot).order_by(Snapshot.ts, Snapshot.metric))
    return Table(
        "Снимки показателей",
        ("Время", "Показатель", "Значение", "Токсичность"),
        [(s.ts, snapshots.LABELS.get(s.metric, s.metric), s.value, s.tox) for s in rows],
    )


TABLES: dict[str, Callable[[AsyncSession], Awaitable[Table]]] = {
    "datasets": datasets_table,
    "changes": changes_table,
    "access": access_table,
    "experiments": experiments_table,
    "redundancy": redundancy_table,
    "snapshots": snapshots_table,
}
