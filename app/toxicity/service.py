"""Доступ к определениям метрик в БД (eco.metric_defs)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.toxicity.defaults import ALL_DEFAULTS
from app.toxicity.metrics import MetricDef
from app.toxicity.models import MetricDefRow


def to_def(row: MetricDefRow) -> MetricDef:
    return MetricDef(
        row.code,
        row.group,
        row.title,
        row.unit,
        row.x_good,
        row.x_bad,
        row.weight,
        row.relative_to_baseline,
        row.weight_source,
    )


async def seed_default_metrics(session: AsyncSession) -> bool:
    """Добавляет недостающие метрики по умолчанию (по коду); существующие не трогает.

    Возвращает True, если что-то добавлено.
    """
    existing = set(await session.scalars(select(MetricDefRow.code)))
    missing = [d for d in ALL_DEFAULTS if d.code not in existing]
    session.add_all(
        MetricDefRow(
            code=d.code,
            group=d.group,
            title=d.title,
            unit=d.unit,
            x_good=d.x_good,
            x_bad=d.x_bad,
            weight=d.weight,
            relative_to_baseline=d.relative_to_baseline,
            weight_source=d.weight_source,
        )
        for d in missing
    )
    return bool(missing)


async def load_definitions(session: AsyncSession, group: str | None = None) -> list[MetricDef]:
    """Определения метрик; без `group` — все группы (A и B)."""
    query = select(MetricDefRow).order_by(MetricDefRow.id)
    if group is not None:
        query = query.where(MetricDefRow.group == group)
    return [to_def(r) for r in await session.scalars(query)]
