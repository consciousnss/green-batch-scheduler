"""Запуск async-кода из синхронных Celery-задач: свежий движок БД на каждый запуск."""

import asyncio
from collections.abc import Awaitable, Callable

from app.core import db


def run_in_worker[T](make_coro: Callable[[], Awaitable[T]]) -> T:
    async def wrapper() -> T:
        try:
            return await make_coro()
        finally:
            await db.dispose_engine()

    db.reset_engine()
    return asyncio.run(wrapper())
