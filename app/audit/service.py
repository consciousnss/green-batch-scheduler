from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AccessLog, ChangeLog

PAGE_SIZE = 50


async def list_changes(session: AsyncSession, page: int = 1) -> tuple[list[ChangeLog], int]:
    total = await session.scalar(select(func.count()).select_from(ChangeLog)) or 0
    rows = await session.scalars(
        select(ChangeLog)
        .order_by(ChangeLog.id.desc())
        .limit(PAGE_SIZE)
        .offset((max(page, 1) - 1) * PAGE_SIZE)
    )
    return list(rows), total


async def list_access(session: AsyncSession, page: int = 1) -> tuple[list[AccessLog], int]:
    total = await session.scalar(select(func.count()).select_from(AccessLog)) or 0
    rows = await session.scalars(
        select(AccessLog)
        .order_by(AccessLog.id.desc())
        .limit(PAGE_SIZE)
        .offset((max(page, 1) - 1) * PAGE_SIZE)
    )
    return list(rows), total
