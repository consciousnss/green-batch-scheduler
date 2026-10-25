from dataclasses import dataclass

from sqlalchemy import func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.models import Dataset
from app.core.errors import ValidationFailed
from app.costs.model import StorageRates
from app.costs.models import StorageProfile


async def load_profile(session: AsyncSession) -> StorageProfile:
    profile = await session.scalar(select(StorageProfile).order_by(StorageProfile.id).limit(1))
    if profile is None:
        raise ValidationFailed(
            "Не задан профиль хранения: добавьте его в разделе «Параметры хранения» "
            "или выполните `make seed`."
        )
    return profile


async def load_rates(session: AsyncSession) -> StorageRates:
    profile = await load_profile(session)
    return StorageRates(profile.rub_per_gb_month, profile.w_per_tb, profile.pue)


@dataclass(frozen=True, slots=True)
class BreakdownRow:
    key: str
    count: int
    size_bytes: int
    monthly_rub: float


async def breakdown(session: AsyncSession, by: str, rates: StorageRates) -> list[BreakdownRow]:
    """Объём и стоимость по категориям или владельцам (только активные датасеты)."""
    column = {"category": Dataset.category, "owner": Dataset.owner_label}.get(by)
    if column is None:
        raise ValidationFailed("Разбивка возможна по категориям и владельцам.")
    key = func.coalesce(column, literal_column("'—'"))
    rows = await session.execute(
        select(key, func.count(), func.coalesce(func.sum(Dataset.size_bytes), 0))
        .where(Dataset.status == "active")
        .group_by(key)
        .order_by(func.sum(Dataset.size_bytes).desc())
    )
    return [BreakdownRow(k, int(n), int(b), rates.monthly_cost_rub(int(b))) for k, n, b in rows]
