from pathlib import Path
from typing import Any

import asyncpg
import pytest

from app.auth.models import Role
from app.backup import dbdump
from app.core.config import get_settings
from tests.conftest import run
from tests.web.helpers import make_user

RESTORE_DB = "gbs_restore_test"


def admin_dsn() -> str:
    return dbdump.with_database(dbdump.asyncpg_dsn(), "postgres")


@pytest.fixture
def restore_db() -> Any:
    run(dbdump.drop_database(admin_dsn(), RESTORE_DB))
    yield dbdump.with_database(dbdump.asyncpg_dsn(), RESTORE_DB)
    run(dbdump.drop_database(admin_dsn(), RESTORE_DB))


def test_dump_is_deterministic_and_counts_rows(tmp_path: Path) -> None:
    make_user("alice", Role.OWNER)
    first = {t.key: t for t in run(dbdump.dump_tables(tmp_path / "a"))}
    second = {t.key: t for t in run(dbdump.dump_tables(tmp_path / "b"))}
    assert first["auth.users"].rows == 1
    assert {k: t.sha256 for k, t in first.items()} == {k: t.sha256 for k, t in second.items()}
    assert set(first) == {dbdump.table_key(t) for t in dbdump.app_tables()}


def test_changed_table_changes_only_its_hash(tmp_path: Path) -> None:
    before = {t.key: t.sha256 for t in run(dbdump.dump_tables(tmp_path / "a"))}
    make_user("bob", Role.PLANNER)
    after = {t.key: t.sha256 for t in run(dbdump.dump_tables(tmp_path / "b"))}
    changed = {k for k in before if before[k] != after[k]}
    assert "auth.users" in changed
    assert "catalog.datasets" not in changed


def test_restore_into_separate_database(tmp_path: Path, restore_db: str) -> None:
    make_user("alice", Role.OWNER)
    make_user("bob", Role.PLANNER)
    dumped = run(dbdump.dump_tables(tmp_path / "dump"))
    revision = run(dbdump.current_revision())
    assert revision

    async def restore() -> dict[str, int]:
        await dbdump.create_database(admin_dsn(), RESTORE_DB)
        await dbdump.migrate(
            dbdump.with_database(get_settings().database_url, RESTORE_DB), revision
        )
        return await dbdump.restore_tables(restore_db, {t.key: t.path for t in dumped})

    counts = run(restore())
    assert counts == {t.key: t.rows for t in dumped}

    async def next_user_id() -> int:
        conn = await asyncpg.connect(restore_db)
        try:
            return int(
                await conn.fetchval(
                    "INSERT INTO auth.users (login, password_hash, role, is_active, created_at) "
                    "VALUES ('new', 'x', 'owner', true, now()) RETURNING id"
                )
            )
        finally:
            await conn.close()

    assert run(next_user_id()) == 3  # последовательность продолжена после восстановленных строк

    again = {t.key: t.sha256 for t in run(dbdump.dump_tables(tmp_path / "again", dsn=restore_db))}
    assert again["catalog.datasets"] == next(
        t.sha256 for t in dumped if t.key == "catalog.datasets"
    )


def test_database_name_is_validated() -> None:
    from app.core.errors import AppError

    with pytest.raises(AppError):
        run(dbdump.create_database(admin_dsn(), 'x"; DROP DATABASE app; --'))
