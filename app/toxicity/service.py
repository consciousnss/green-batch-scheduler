"""Доступ к определениям метрик в БД (eco.metric_defs)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.toxicity.defaults import DEFAULT_GROUP_A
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
    """Добавляет метрики по умолчанию, если справочник пуст. Возвращает True, если добавил."""
    if await session.scalar(select(MetricDefRow.id).limit(1)) is not None:
        return False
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
        for d in DEFAULT_GROUP_A
    )
    return True


async def load_definitions(session: AsyncSession, group: str = "A") -> list[MetricDef]:
    rows = await session.scalars(
        select(MetricDefRow).where(MetricDefRow.group == group).order_by(MetricDefRow.id)
    )
    return [to_def(r) for r in rows]
