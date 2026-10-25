import asyncio
import os
import tempfile
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from cryptography.fernet import Fernet
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

# До импорта приложения: NullPool, чтобы соединения не жили дольше своего event loop
os.environ["DB_NULL_POOL"] = "1"


def _test_database_url() -> str:
    """Тесты работают в отдельной БД `<имя>_test`, чтобы не мешать dev-стеку."""
    from app.core.config import Settings

    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    base = make_url(os.environ.get("DATABASE_URL", Settings(_env_file=None).database_url))
    return base.set(database=f"{base.database}_test").render_as_string(hide_password=False)


os.environ["DATABASE_URL"] = _test_database_url()
# Ключ шифрования и корень датасетов — только для тестов (во временном каталоге)
os.environ["FERNET_KEY"] = Fernet.generate_key().decode()
DATASETS_ROOT = Path(tempfile.mkdtemp(prefix="gbs-datasets-"))
os.environ["DATASETS_DIR"] = str(DATASETS_ROOT)

from app.core import db  # noqa: E402
from app.core.config import get_settings  # noqa: E402

TABLES = (
    "audit.change_log, audit.access_log, auth.users, catalog.datasets, catalog.jobs, "
    "catalog.sources, catalog.traces, catalog.node_profiles, catalog.tariffs, "
    "sim.experiments, sim.runs, sim.run_metrics, sim.power_series, "
    "eco.metric_defs, eco.recommendations, eco.storage_profiles, eco.duplicate_decisions, eco.snapshots, "
    "ops.backups, ops.backup_files, ops.restores, ops.retention_rules, ops.deletion_requests"
)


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


async def _ensure_database(url: str) -> None:
    target = make_url(url)
    admin = create_async_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": target.database}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    finally:
        await admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def test_database() -> None:
    """Создать тестовую БД (если нет) и привести схему к последней миграции."""
    get_settings.cache_clear()
    asyncio.run(_ensure_database(get_settings().database_url))
    command.upgrade(AlembicConfig("alembic.ini"), "head")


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
