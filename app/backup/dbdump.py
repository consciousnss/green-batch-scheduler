"""Логический дамп и восстановление таблиц приложения через asyncpg COPY (ADR-0013).

Дамп каждой таблицы — CSV с заголовком, строки упорядочены по первичному ключу (иначе по всем
столбцам), поэтому одинаковое содержимое даёт одинаковый SHA-256. Все таблицы читаются в одной
транзакции REPEATABLE READ — согласованный срез.
"""

import asyncio
import contextlib
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import asyncpg
from sqlalchemy import Table
from sqlalchemy.engine import make_url

import app.audit.models  # noqa: F401
import app.auth.models  # noqa: F401
import app.backup.models  # noqa: F401
import app.catalog.models  # noqa: F401
import app.costs.models  # noqa: F401
import app.experiments.models  # noqa: F401
import app.lifecycle.models  # noqa: F401
import app.redundancy.models  # noqa: F401
import app.reports.models  # noqa: F401
import app.toxicity.models  # noqa: F401
from app.core.config import get_settings
from app.core.db import Base
from app.core.errors import AppError, BackupIntegrityError

DB_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def table_key(table: Table) -> str:
    return f"{table.schema}.{table.name}"


def app_tables() -> list[Table]:
    """Таблицы приложения в порядке зависимостей по внешним ключам."""
    return [t for t in Base.metadata.sorted_tables if t.schema]


def dump_path(key: str) -> str:
    return f"db/{key}.csv"


def key_from_path(path: str) -> str:
    return path.removeprefix("db/").removesuffix(".csv")


def asyncpg_dsn(url: str | None = None) -> str:
    parsed = make_url(url or get_settings().database_url).set(drivername="postgresql")
    return parsed.render_as_string(hide_password=False)


def with_database(url: str, name: str) -> str:
    return make_url(url).set(database=name).render_as_string(hide_password=False)


_SETVAL = (
    "SELECT setval(pg_get_serial_sequence($1, $2), "
    'COALESCE((SELECT max("{c}") FROM {t}), 1), (SELECT max("{c}") FROM {t}) IS NOT NULL)'
)


def qualified(table: Table) -> str:
    return f'"{table.schema}"."{table.name}"'


def _order_by(table: Table) -> str:
    columns = list(table.primary_key.columns) or list(table.columns)
    return ", ".join(f'"{c.name}"' for c in columns)


@dataclass(frozen=True, slots=True)
class DumpedTable:
    key: str
    path: Path
    rows: int
    sha256: str
    size: int


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def describe(key: str, path: Path, rows: int) -> DumpedTable:
    return DumpedTable(key, path, rows, sha256_path(path), path.stat().st_size)


def prepare_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


async def current_revision(dsn: str | None = None) -> str | None:
    conn = await asyncpg.connect(dsn or asyncpg_dsn())
    try:
        exists = await conn.fetchval("SELECT to_regclass('public.alembic_version') IS NOT NULL")
        return (
            str(await conn.fetchval("SELECT version_num FROM public.alembic_version"))
            if exists
            else None
        )
    finally:
        await conn.close()


async def dump_tables(dest: Path, dsn: str | None = None) -> list[DumpedTable]:
    prepare_dir(dest)
    conn = await asyncpg.connect(dsn or asyncpg_dsn())
    result: list[DumpedTable] = []
    try:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            for table in app_tables():
                key = table_key(table)
                path = dest / f"{key}.csv"
                query = f'SELECT * FROM "{table.schema}"."{table.name}" ORDER BY {_order_by(table)}'
                status = await conn.copy_from_query(
                    query, output=str(path), format="csv", header=True
                )
                rows = int(status.rsplit(" ", 1)[1])
                result.append(describe(key, path, rows))
    finally:
        await conn.close()
    return result


async def create_database(admin_dsn: str, name: str) -> None:
    if not DB_NAME.match(name):
        raise AppError("Имя БД для восстановления: латинские буквы, цифры и «_».")
    conn = await asyncpg.connect(admin_dsn)
    try:
        if await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            raise AppError(f"БД «{name}» уже существует: выберите другое имя для восстановления.")
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


async def drop_database(admin_dsn: str, name: str) -> None:
    if not DB_NAME.match(name):
        raise AppError("Недопустимое имя БД.")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


async def migrate(url: str, revision: str) -> None:
    """`alembic upgrade <revision>` для заданной БД в отдельном процессе."""
    env = {**os.environ, "DATABASE_URL": url}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "alembic", "upgrade", revision,
        cwd=PROJECT_ROOT, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )  # fmt: skip
    output, _ = await proc.communicate()
    if proc.returncode != 0:
        raise AppError(f"Не удалось создать схему в БД восстановления: {output.decode()[-500:]}")


async def restore_tables(dsn: str, files: dict[str, Path]) -> dict[str, int]:
    """Загружает дампы в БД с готовой схемой; возвращает число строк по таблицам."""
    conn = await asyncpg.connect(dsn)
    counts: dict[str, int] = {}
    try:
        async with conn.transaction():
            # без прав суперпользователя полагаемся на порядок таблиц
            with contextlib.suppress(asyncpg.InsufficientPrivilegeError):
                await conn.execute("SET LOCAL session_replication_role = replica")
            for table in app_tables():
                key = table_key(table)
                source = files.get(key)
                if source is None:
                    raise BackupIntegrityError(f"В копии нет дампа таблицы «{key}».")
                await conn.copy_to_table(
                    table.name,
                    source=str(source),
                    schema_name=table.schema,
                    format="csv",
                    header=True,
                )
                counts[key] = int(
                    await conn.fetchval(f'SELECT count(*) FROM "{table.schema}"."{table.name}"')
                )
                for column in table.primary_key.columns:
                    if len(table.primary_key.columns) == 1 and column.type.python_type is int:
                        await conn.execute(
                            _SETVAL.format(t=qualified(table), c=column.name),
                            qualified(table),
                            column.name,
                        )
    finally:
        await conn.close()
    return counts
