"""Тестовые пользователи: по одному на роль. Пароль берётся из SEED_PASSWORD."""

import asyncio
import sys

from sqlalchemy import select

from app.audit import listeners
from app.auth import service
from app.auth.models import Role, User
from app.core.config import get_settings
from app.core.db import session_scope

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


def main() -> int:
    password = get_settings().seed_password
    if not password:
        print("Задайте SEED_PASSWORD в .env (не короче 8 символов).", file=sys.stderr)
        return 1
    listeners.install()
    created = asyncio.run(seed_users(password))
    print("Созданы пользователи: " + (", ".join(created) or "нет (уже существуют)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
