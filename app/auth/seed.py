"""Демо-данные: пользователи (по одному на роль) и заготовки профиля узла и тарифа.

Пароль пользователей берётся из SEED_PASSWORD. Числовые значения профиля и тарифа — ЗАГЛУШКИ
(в поле «источник» стоит TODO): их нужно заменить данными SPECpower / паспорта сервера / тарифа.
"""

import asyncio
import sys

from sqlalchemy import select

from app.audit import listeners
from app.auth import service
from app.auth.models import Role, User
from app.catalog.models import NodeProfile, Tariff
from app.core.config import get_settings
from app.core.db import session_scope
from app.costs.models import StorageProfile
from app.toxicity.service import seed_default_metrics

SEED_USERS: tuple[tuple[str, Role], ...] = (
    ("owner", Role.OWNER),
    ("planner", Role.PLANNER),
    ("admin", Role.ADMIN),
    ("auditor", Role.AUDITOR),
)


async def seed_users(password: str) -> list[str]:
    """Создаёт отсутствующих пользователей; существующих не трогает. Возвращает созданные логины."""
    created: list[str] = []
    async with session_scope() as session:
        for login, role in SEED_USERS:
            if await session.scalar(select(User.id).where(User.login == login)) is None:
                await service.create_user(session, login, password, role)
                created.append(login)
        await session.commit()
    return created


PLACEHOLDER_SOURCE = "ЗАГЛУШКА (TODO): заменить значениями из SPECpower / паспорта сервера / тарифа"


async def seed_catalog() -> list[str]:
    created: list[str] = []
    async with session_scope() as session:
        if (
            await session.scalar(select(NodeProfile.id).where(NodeProfile.name == "demo-node"))
            is None
        ):
            session.add(
                NodeProfile(
                    name="demo-node",
                    cores=32,
                    p_idle_w=100.0,
                    p_max_w=350.0,
                    p_off_w=5.0,
                    p_boot_w=200.0,
                    boot_s=120.0,
                    shutdown_s=60.0,
                    source=PLACEHOLDER_SOURCE,
                )
            )
            created.append("профиль узла demo-node")
        if await session.scalar(select(Tariff.id).where(Tariff.name == "demo-tariff")) is None:
            session.add(
                Tariff(
                    name="demo-tariff",
                    zones=[
                        {"name": "ночь", "start_hour": 0, "end_hour": 7, "rub_per_kwh": 3.0},
                        {"name": "день", "start_hour": 7, "end_hour": 23, "rub_per_kwh": 6.0},
                        {
                            "name": "ночь (вечер)",
                            "start_hour": 23,
                            "end_hour": 24,
                            "rub_per_kwh": 3.0,
                        },
                    ],
                    co2_kg_per_kwh=0.4,
                    source=PLACEHOLDER_SOURCE,
                )
            )
            created.append("тариф demo-tariff")
        if await session.scalar(select(StorageProfile.id).limit(1)) is None:
            session.add(
                StorageProfile(
                    name="demo-storage",
                    rub_per_gb_month=2.0,
                    w_per_tb=6.0,
                    pue=1.4,
                    source=PLACEHOLDER_SOURCE,
                )
            )
            created.append("профиль хранения demo-storage")
        if await seed_default_metrics(session):
            created.append("метрики группы A (заглушки весов)")
        await session.commit()
    return created


async def seed_all(password: str) -> tuple[list[str], list[str]]:
    """Один event loop на оба шага: движок БД кэшируется и привязан к своему loop."""
    return await seed_users(password), await seed_catalog()


def main() -> int:
    password = get_settings().seed_password
    if not password:
        print("Задайте SEED_PASSWORD в .env (не короче 8 символов).", file=sys.stderr)
        return 1
    listeners.install()
    users, catalog = asyncio.run(seed_all(password))
    print("Созданы пользователи: " + (", ".join(users) or "нет (уже существуют)"))
    print("Созданы заготовки: " + (", ".join(catalog) or "нет (уже существуют)"))
    print("Внимание: значения профиля узла и тарифа — заглушки, замените их в разделе «Каталог».")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
