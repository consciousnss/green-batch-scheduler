from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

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
