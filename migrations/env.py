"""Окружение Alembic (async). URL берётся из Settings, а не из alembic.ini."""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

# Модели должны быть импортированы, чтобы попасть в Base.metadata (autogenerate)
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

target_metadata = Base.metadata


def _include_object(obj, name, type_, reflected, compare_to) -> bool:  # type: ignore[no-untyped-def]
    # Служебная таблица Alembic не входит в метаданные — не даём autogenerate её удалять
    return not (type_ == "table" and name == "alembic_version")


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        include_object=_include_object,
        version_table_schema="public",
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async() -> None:
    engine = create_async_engine(get_settings().database_url)
    async with engine.connect() as connection:
        await connection.run_sync(_configure)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=get_settings().database_url, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_async())
