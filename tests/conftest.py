import asyncio
import os
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

# До импорта приложения: NullPool, чтобы соединения не жили дольше своего event loop
os.environ["DB_NULL_POOL"] = "1"

from app.core import db  # noqa: E402
from app.core.config import get_settings  # noqa: E402

TABLES = "audit.change_log, audit.access_log, auth.users"


def run[T](coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


async def _reset() -> None:
    async with db.session_scope() as s:
        await s.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        await s.commit()
    r = Redis.from_url(get_settings().redis_url)
    try:
        for key in await r.keys("rl:*"):
            await r.delete(key)
    finally:
        await r.aclose()


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    get_settings.cache_clear()
    db.reset_engine()
    run(_reset())
    db.reset_engine()
    yield
    db.reset_engine()


def with_session[T](fn: Callable[..., Awaitable[T]]) -> Callable[..., T]:
    """Выполнить корутину fn(session, ...) в отдельном event loop и закоммитить."""

    def wrapper(*args: Any, **kwargs: Any) -> T:
        async def inner() -> T:
            async with db.session_scope() as s:
                result = await fn(s, *args, **kwargs)
                await s.commit()
                return result

        try:
            return run(inner())
        finally:
            db.reset_engine()

    return wrapper
