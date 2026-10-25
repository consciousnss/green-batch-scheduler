import base64
import os
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis as SyncRedis
from sqlalchemy import select

from app.auth.models import Role
from app.backup import tasks
from app.backup.models import Backup, Restore
from app.core.config import get_settings
from app.main import create_app
from tests.conftest import run, with_session
from tests.web.helpers import csrf_from, login, make_user


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.setenv("BACKUP_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("DATASETS_DIR", str(tmp_path / "datasets"))
    get_settings.cache_clear()
    redis = SyncRedis.from_url(get_settings().redis_url)
    redis.delete(tasks.LOCK_KEY)
    redis.close()


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple[Any, ...]]]:
    calls: list[tuple[str, tuple[Any, ...]]] = []

    class FakeTask:
        def __init__(self, name: str) -> None:
            self.name = name

        def delay(self, *args: Any) -> Any:
            calls.append((self.name, args))
            return type("R", (), {"id": "task-1"})()

    from app.backup import router

    monkeypatch.setattr(router, "run_backup_task", FakeTask("run"))
    monkeypatch.setattr(router, "verify_backup_task", FakeTask("verify"))
    monkeypatch.setattr(router, "restore_backup_task", FakeTask("restore"))
    return calls


def client_as(role: Role) -> TestClient:
    client = TestClient(create_app(), raise_server_exceptions=False)
    make_user(role.value, role)
    assert login(client, role.value) == 303
    return client


@pytest.mark.parametrize(
    ("role", "status"),
    [(Role.ADMIN, 200), (Role.PLANNER, 403), (Role.AUDITOR, 403), (Role.OWNER, 403)],
)
def test_page_is_admin_only(role: Role, status: int) -> None:
    assert client_as(role).get("/backups").status_code == status


def test_non_admin_cannot_start_backup(queued: list[Any]) -> None:
    client = client_as(Role.PLANNER)
    token = csrf_from(client, "/")
    assert client.post("/backups", data={"csrf_token": token, "kind": "full"}).status_code == 403
    assert queued == []


def test_csrf_is_required(queued: list[Any]) -> None:
    client = client_as(Role.ADMIN)
    assert client.post("/backups", data={"kind": "full"}).status_code == 403
    assert queued == []


def test_admin_starts_backup_and_lock_prevents_second(queued: list[Any]) -> None:
    client = client_as(Role.ADMIN)
    token = csrf_from(client, "/backups")
    first = client.post(
        "/backups", data={"csrf_token": token, "kind": "full"}, follow_redirects=False
    )
    assert first.status_code == 303
    assert [name for name, _ in queued] == ["run"]
    second = client.post("/backups", data={"csrf_token": token, "kind": "incremental"})
    assert second.status_code == 409
    assert "выполняется" in client.get("/backups").text


def test_unknown_kind_is_rejected(queued: list[Any]) -> None:
    client = client_as(Role.ADMIN)
    token = csrf_from(client, "/backups")
    response = client.post("/backups", data={"csrf_token": token, "kind": "differential"})
    assert response.status_code == 422 and queued == []


def test_missing_key_is_reported(monkeypatch: pytest.MonkeyPatch, queued: list[Any]) -> None:
    monkeypatch.setenv("BACKUP_KEY", "")
    get_settings.cache_clear()
    client = client_as(Role.ADMIN)
    assert "Не задан BACKUP_KEY" in client.get("/backups").text
    token = csrf_from(client, "/backups")
    assert client.post("/backups", data={"csrf_token": token, "kind": "full"}).status_code == 422


@with_session
async def _make_done_backup(s: Any) -> int:
    record = Backup(uid="20261025T000000-full", kind="full", status="done")
    s.add(record)
    await s.commit()
    return int(record.id)


def test_restore_creates_record_with_safe_targets(queued: list[Any]) -> None:
    backup_id = _make_done_backup()
    client = client_as(Role.ADMIN)
    token = csrf_from(client, "/backups")
    response = client.post(
        f"/backups/{backup_id}/restore", data={"csrf_token": token}, follow_redirects=False
    )
    assert response.status_code == 303

    @with_session
    async def restores(s: Any) -> list[Restore]:
        return list(await s.scalars(select(Restore)))

    (restore,) = restores()
    assert restore.target_db == f"restore_{restore.id}"
    assert (restore.target_dir or "").endswith(f"restore/{restore.id}")
    assert queued[0][0] == "restore"


def test_verify_requires_finished_backup(queued: list[Any]) -> None:
    @with_session
    async def running(s: Any) -> int:
        record = Backup(uid="pending-x", kind="full", status="running")
        s.add(record)
        await s.commit()
        return int(record.id)

    backup_id = running()
    client = client_as(Role.ADMIN)
    token = csrf_from(client, "/backups")
    assert (
        client.post(f"/backups/{backup_id}/verify", data={"csrf_token": token}).status_code == 409
    )
    assert client.post("/backups/9999/verify", data={"csrf_token": token}).status_code == 404


def test_tasks_run_backup_end_to_end(tmp_path: Any) -> None:
    (tmp_path / "datasets").mkdir()
    (tmp_path / "datasets" / "x.txt").write_text("x")

    @with_session
    async def create(s: Any) -> int:
        record = Backup(uid="pending-1", kind="full", status="running")
        s.add(record)
        await s.commit()
        return int(record.id)

    backup_id = create()
    assert run(tasks.backup_job(backup_id, None))["state"] == "done"

    @with_session
    async def fetch(s: Any) -> Backup:
        row: Backup | None = await s.get(Backup, backup_id)
        assert row is not None
        return row

    row = fetch()
    assert row.status == "done" and row.uid.endswith("-full")
    assert run(tasks.verify_job(backup_id, None))["state"] == "ok"
    nightly = run(tasks.nightly_job())
    assert nightly["state"] == "done"
