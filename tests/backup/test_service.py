"""Приёмка M6: full → изменения → incremental → «авария» → restore → хеши совпадают."""

import base64
import os
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from sqlalchemy import select

from app.auth.models import Role
from app.backup import dbdump, service
from app.backup.models import Backup, BackupFile
from app.backup.targets import LocalTarget
from app.core.clock import FakeClock
from app.core.config import get_settings
from app.core.errors import AppError, BackupIntegrityError, Conflict, ValidationFailed
from tests.conftest import run, with_session
from tests.web.helpers import make_user

RESTORE_DB = "gbs_acceptance_restore"
START = datetime(2026, 10, 25, 3, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[dict[str, Any]]:
    datasets = tmp_path / "datasets"
    (datasets / "raw").mkdir(parents=True)
    (datasets / "raw" / "a.csv").write_text("a,1\n")
    (datasets / "raw" / "b.csv").write_text("b,2\n" * 100)
    (datasets / "readme.txt").write_text("hello")
    settings = get_settings().model_copy(
        update={
            "backup_key": base64.b64encode(os.urandom(32)).decode(),
            "backup_dir": tmp_path / "backups",
            "datasets_dir": datasets,
            "backup_keep_chains": 2,
        }
    )
    admin = dbdump.with_database(dbdump.asyncpg_dsn(), "postgres")
    run(dbdump.drop_database(admin, RESTORE_DB))
    yield {
        "settings": settings,
        "clock": FakeClock(START),
        "target": LocalTarget(tmp_path / "backups"),
        "datasets": datasets,
        "tmp": tmp_path,
    }
    run(dbdump.drop_database(admin, RESTORE_DB))


@with_session
async def backup(s: Any, env: dict[str, Any], kind: str) -> Backup:
    env["clock"].advance(timedelta(hours=1))
    return await service.run_backup(
        s, kind, clock=env["clock"], target=env["target"], settings=env["settings"]
    )


def tree(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): service._hash_file(p)
        for p in root.rglob("*")
        if p.is_file()
    }


def test_full_incremental_disaster_restore(env: dict[str, Any]) -> None:
    make_user("alice", Role.OWNER)
    full = backup(env, "full")
    assert (full.kind, full.status) == ("full", "done")

    datasets: Path = env["datasets"]
    (datasets / "raw" / "a.csv").write_text("a,CHANGED\n")  # изменён
    (datasets / "raw" / "c.csv").write_text("c,3\n")  # добавлен
    (datasets / "readme.txt").unlink()  # удалён
    make_user("bob", Role.PLANNER)
    incr = backup(env, "incremental")
    expected_files = tree(datasets)

    @with_session
    async def files_of(s: Any, uid: str) -> dict[str, str]:
        backup_row = await s.scalar(select(Backup).where(Backup.uid == uid))
        rows = await s.scalars(select(BackupFile).where(BackupFile.backup_id == backup_row.id))
        return {r.path: r.state for r in rows}

    changes = files_of(incr.uid)
    assert changes["datasets/raw/a.csv"] == "changed"
    assert changes["datasets/raw/c.csv"] == "added"
    assert changes["datasets/readme.txt"] == "deleted"
    assert "datasets/raw/b.csv" not in changes  # не менялся — в инкремент не попал
    assert "db/auth.users.csv" in changes and "db/catalog.datasets.csv" not in changes
    assert incr.entries_count < full.entries_count

    shutil.rmtree(datasets)  # «авария»: каталог датасетов потерян

    restore_dir = env["tmp"] / "restored"
    result = run(
        service.restore_backup(
            incr.uid,
            target_dir=restore_dir,
            target_db=RESTORE_DB,
            target=env["target"],
            settings=env["settings"],
        )
    )
    assert result.ok, result.problems
    assert tree(restore_dir / "datasets") == expected_files
    assert result.tables_checked == len(dbdump.app_tables())

    async def logins() -> list[str]:
        conn = await asyncpg.connect(dbdump.with_database(dbdump.asyncpg_dsn(), RESTORE_DB))
        try:
            return [
                r["login"] for r in await conn.fetch("SELECT login FROM auth.users ORDER BY id")
            ]
        finally:
            await conn.close()

    assert run(logins()) == ["alice", "bob"]


def test_restore_of_full_copy_shows_state_at_that_time(env: dict[str, Any]) -> None:
    full = backup(env, "full")
    (env["datasets"] / "raw" / "a.csv").write_text("later")
    backup(env, "incremental")
    result = run(
        service.restore_backup(
            full.uid, target_dir=env["tmp"] / "old", target=env["target"], settings=env["settings"]
        )
    )
    assert result.ok
    assert (env["tmp"] / "old" / "datasets" / "raw" / "a.csv").read_text() == "a,1\n"
    assert (env["tmp"] / "old" / "datasets" / "readme.txt").exists()


def test_verify_detects_corruption_and_restore_refuses(env: dict[str, Any]) -> None:
    full = backup(env, "full")

    @with_session
    async def verify(s: Any, uid: str) -> service.VerifyResult:
        return await service.verify_backup(
            s, uid, clock=env["clock"], target=env["target"], settings=env["settings"]
        )

    assert verify(full.uid).ok

    victim = next((env["tmp"] / "backups" / full.uid).rglob("a.csv.enc"))
    raw = bytearray(victim.read_bytes())
    raw[-1] ^= 1
    victim.write_bytes(raw)
    bad = verify(full.uid)
    assert not bad.ok and any("a.csv" in p for p in bad.problems)

    @with_session
    async def status(s: Any) -> tuple[str | None, str | None]:
        row = await s.scalar(select(Backup).where(Backup.uid == full.uid))
        return row.verify_status, row.verify_message

    assert status()[0] == "failed"
    restored = run(
        service.restore_backup(
            full.uid, target_dir=env["tmp"] / "bad", target=env["target"], settings=env["settings"]
        )
    )
    assert not restored.ok


def test_missing_object_is_reported(env: dict[str, Any]) -> None:
    full = backup(env, "full")
    next((env["tmp"] / "backups" / full.uid).rglob("b.csv.enc")).unlink()

    @with_session
    async def verify(s: Any) -> service.VerifyResult:
        return await service.verify_backup(
            s, full.uid, target=env["target"], settings=env["settings"]
        )

    assert any("отсутствует" in p for p in verify().problems)


def test_wrong_key_cannot_read_backups(env: dict[str, Any]) -> None:
    backup(env, "full")
    other = env["settings"].model_copy(
        update={"backup_key": base64.b64encode(os.urandom(32)).decode()}
    )
    with pytest.raises(BackupIntegrityError):
        run(
            service.restore_backup(
                "x", target_dir=env["tmp"] / "r", target=env["target"], settings=other
            )
        )


def test_incremental_without_full_is_refused(env: dict[str, Any]) -> None:
    with pytest.raises(Conflict):
        backup(env, "incremental")
    with pytest.raises(ValidationFailed):
        backup(env, "weekly")


def test_auto_kind_and_chain_pruning(env: dict[str, Any]) -> None:
    first = backup(env, "auto")
    assert first.kind == "full"
    assert backup(env, "auto").kind == "incremental"
    env["clock"].advance(timedelta(days=8))
    second_full = backup(env, "auto")
    assert second_full.kind == "full"
    env["clock"].advance(timedelta(days=8))
    third_full = backup(env, "auto")  # keep_chains=2 → первая цепочка удалена целиком
    assert third_full.kind == "full"

    @with_session
    async def uids(s: Any) -> set[str]:
        return {b.uid for b in await s.scalars(select(Backup))}

    left = uids()
    assert first.uid not in left and second_full.uid in left and third_full.uid in left
    assert not env["target"].list(f"{first.uid}/")
    result = run(
        service.restore_backup(
            third_full.uid,
            target_dir=env["tmp"] / "r",
            target=env["target"],
            settings=env["settings"],
        )
    )
    assert result.ok


def test_failed_backup_leaves_no_partial_copy(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}
    original = service._stage_and_put

    def flaky(*args: Any) -> int:
        calls["n"] += 1
        if calls["n"] == 3:
            raise AppError("диск переполнен")
        return original(*args)

    monkeypatch.setattr(service, "_stage_and_put", flaky)
    with pytest.raises(AppError):
        backup(env, "full")
    assert env["target"].list("") == []

    @with_session
    async def rows(s: Any) -> list[Backup]:
        return list(await s.scalars(select(Backup)))

    only = rows()
    assert [(b.status, b.message) for b in only] == [("failed", "диск переполнен")]


def test_manifest_path_traversal_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(BackupIntegrityError):
        service._safe_join(tmp_path / "d", "../../etc/passwd")
