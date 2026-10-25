import re
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from app.auth.models import Role
from app.core.config import get_settings
from app.inventory import tasks
from app.inventory.progress import lock_key, progress_key
from app.main import create_app
from tests.conftest import DATASETS_ROOT, with_session
from tests.inventory.test_swf import SAMPLE
from tests.web.helpers import csrf_from, login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def as_role(client: TestClient, role: Role) -> None:
    make_user(role.value, role)
    assert login(client, role.value) == 303


def _create_fs(client: TestClient, name: str = "demo", path: str = "") -> Any:
    token = csrf_from(client, "/catalog/sources/new")
    return client.post(
        "/catalog/sources",
        data={"csrf_token": token, "name": name, "kind": "fs", "fs_path": path},
        follow_redirects=False,
    )


def _source_id(client: TestClient) -> int:
    match = re.search(r"/catalog/sources/(\d+)/edit", client.get("/catalog/sources").text)
    assert match
    return int(match.group(1))


@pytest.mark.parametrize(
    ("role", "status"),
    [(Role.PLANNER, 200), (Role.ADMIN, 200), (Role.OWNER, 403), (Role.AUDITOR, 403)],
)
def test_source_form_rbac(client: TestClient, role: Role, status: int) -> None:
    as_role(client, role)
    assert client.get("/catalog/sources/new").status_code == status


def test_create_fs_source_and_path_confinement(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    (DATASETS_ROOT / "demo").mkdir(exist_ok=True)
    assert _create_fs(client, "demo", "demo").status_code == 303
    assert "demo" in client.get("/catalog/sources").text
    for evil in ("../../etc", "/etc", "demo/../../.."):
        response = _create_fs(client, f"evil-{len(evil)}", evil)
        assert response.status_code == 422, evil
        assert "внутри" in response.text
    assert _create_fs(client, "demo", "demo").status_code == 422  # дубликат названия


def test_s3_secrets_are_encrypted_and_never_shown(client: TestClient) -> None:
    as_role(client, Role.ADMIN)
    token = csrf_from(client, "/catalog/sources/new")
    response = client.post(
        "/catalog/sources",
        data={
            "csrf_token": token,
            "name": "bucket",
            "kind": "s3",
            "s3_endpoint": "http://s3:8333",
            "s3_bucket": "datasets",
            "s3_access_key": "AKIA-VISIBLE",
            "s3_secret_key": "TOP-SECRET-VALUE",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    source_id = _source_id(client)
    edit = client.get(f"/catalog/sources/{source_id}/edit").text
    assert "TOP-SECRET-VALUE" not in edit and "AKIA-VISIBLE" not in edit
    assert "datasets" in edit
    assert "TOP-SECRET-VALUE" not in client.get("/catalog/sources").text

    # пустые секреты при правке = оставить прежние
    token = csrf_from(client, f"/catalog/sources/{source_id}/edit")
    client.post(
        f"/catalog/sources/{source_id}",
        data={
            "csrf_token": token,
            "name": "bucket2",
            "s3_endpoint": "http://s3:8333",
            "s3_bucket": "datasets",
        },
    )
    from app.catalog.models import Source
    from app.core.crypto import get_crypto

    @with_session
    async def stored(s: Any) -> dict[str, Any]:
        src = await s.get(Source, source_id)
        assert "TOP-SECRET" not in src.params_encrypted
        return get_crypto().decrypt_json(src.params_encrypted)

    assert stored()["secret_key"] == "TOP-SECRET-VALUE"

    # в журнале изменений параметры замаскированы
    page = client.get("/audit?tab=changes").text
    assert "TOP-SECRET" not in page and "gAAAA" not in page


def test_invalid_s3_endpoint(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    token = csrf_from(client, "/catalog/sources/new")
    response = client.post(
        "/catalog/sources",
        data={
            "csrf_token": token,
            "name": "x",
            "kind": "s3",
            "s3_endpoint": "file:///etc",
            "s3_bucket": "b",
        },
    )
    assert response.status_code == 422 and "http" in response.text


def test_connection_check_reports_both_outcomes(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    (DATASETS_ROOT / "alive").mkdir(exist_ok=True)
    _create_fs(client, "alive", "alive")
    _create_fs(client, "dead", "dead-dir")
    html = client.get("/catalog/sources").text
    ids = re.findall(r"/catalog/sources/(\d+)/test", html)
    token = csrf_from(client, "/about")
    texts = []
    for i in ids:
        # POST → редирект на список, где показано сообщение (flash)
        texts.append(client.post(f"/catalog/sources/{i}/test", data={"csrf_token": token}).text)
    joined = " ".join(texts)
    assert "доступен." in joined and "недоступен" in joined


def test_scan_start_lock_and_progress(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[int, int | None]] = []

    def fake_delay(source_id: int, actor_id: int | None = None) -> Any:
        started.append((source_id, actor_id))
        return SimpleNamespace(id="task-123")

    monkeypatch.setattr(tasks.scan_source_task, "delay", fake_delay)
    as_role(client, Role.PLANNER)
    (DATASETS_ROOT / "demo").mkdir(exist_ok=True)
    _create_fs(client, "demo", "demo")
    source_id = _source_id(client)
    token = csrf_from(client, "/about")
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    try:
        response = client.post(
            f"/catalog/sources/{source_id}/scan", data={"csrf_token": token}, follow_redirects=False
        )
        assert response.status_code == 303
        assert response.headers["location"].startswith("/catalog/sources/scan/task-123")
        assert started == [(source_id, 1)]
        assert redis.exists(lock_key(source_id))
        # повторный запуск, пока идёт первый
        again = client.post(f"/catalog/sources/{source_id}/scan", data={"csrf_token": token})
        assert again.status_code == 409 and "уже выполняется" in again.text

        page = client.get("/catalog/sources/scan/task-123")
        assert "Ожидание запуска" in page.text
        redis.hset(
            progress_key("task-123"),
            mapping={"state": "running", "done": 5, "total": 10, "message": "Сканирование…"},
        )
        part = client.get("/catalog/sources/scan/task-123", headers={"HX-Request": "true"})
        assert (
            "<html" not in part.text
            and 'hx-trigger="every 1s"' in part.text
            and "5 из 10" in part.text
        )
        redis.hset(
            progress_key("task-123"),
            mapping={"state": "failed", "done": 0, "total": -1, "message": "Каталог недоступен"},
        )
        done = client.get("/catalog/sources/scan/task-123", headers={"HX-Request": "true"})
        assert "Каталог недоступен" in done.text and "hx-trigger" not in done.text
    finally:
        redis.delete(progress_key("task-123"), lock_key(source_id))
        redis.close()


def test_scan_denied_for_auditor(client: TestClient) -> None:
    as_role(client, Role.AUDITOR)
    token = csrf_from(client, "/about")
    assert client.post("/catalog/sources/1/scan", data={"csrf_token": token}).status_code == 403


def test_celery_task_end_to_end() -> None:
    """Задача целиком: тот же код, что в worker (свежий движок БД, Redis-прогресс)."""
    from app.catalog.models import Source
    from app.core.crypto import get_crypto

    root = DATASETS_ROOT / "e2e"
    root.mkdir(exist_ok=True)
    (root / "x.csv").write_text("1")

    @with_session
    async def prepare(s: Any) -> int:
        src = Source(
            name="e2e", kind="fs", params_encrypted=get_crypto().encrypt_json({"path": "e2e"})
        )
        s.add(src)
        await s.flush()
        return int(src.id)

    source_id = prepare()
    result = tasks.scan_source_task.apply(args=(source_id, None), task_id="e2e-task").get()
    assert result["state"] == "done" and "новых: 1" in result["message"]
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    try:
        assert redis.hget(progress_key("e2e-task"), "state") == "done"
        assert not redis.exists(lock_key(source_id))
    finally:
        redis.delete(progress_key("e2e-task"))
        redis.close()


def _upload(
    client: TestClient, content: bytes = SAMPLE.encode(), name: str = "demo.swf", **form: str
) -> Any:
    token = csrf_from(client, "/catalog/traces/import")
    return client.post(
        "/catalog/traces/import",
        data={"csrf_token": token, "seed": "42", "share": "0.5", **form},
        files={"file": (name, content)},
        follow_redirects=False,
    )


def test_trace_import_flow(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    response = _upload(client)
    assert response.status_code == 303
    detail = client.get(response.headers["location"])
    assert "отброшенных строках (7)" in detail.text and "отменённые задания: 1" in detail.text
    assert "demo.swf" in client.get("/catalog/traces").text
    trace_id = response.headers["location"].rsplit("/", 1)[1]
    jobs = client.get(f"/catalog/jobs?trace={trace_id}&sort=external_id").text
    assert "Всего: 3" in jobs
    assert "Всего: 0" in client.get("/catalog/jobs?trace=999").text
    # та же трасса второй раз
    again = _upload(client)
    assert again.status_code == 422 and "уже импортирована" in again.text


def test_trace_import_validation(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    assert "не найдено ни одного" in _upload(client, "; пусто\n".encode(), "e.swf").text
    assert _upload(client, b"").status_code == 422
    assert "Seed" in _upload(client, seed="abc").text
    assert "от 0 до 1" in _upload(client, share="2").text


def test_trace_import_deterministic_for_same_seed(client: TestClient) -> None:
    def deadlines() -> list[str]:
        resp = client.get("/catalog/jobs?sort=external_id").text
        return re.findall(r"<td>(\d+\.\d+)</td>", resp)

    as_role(client, Role.PLANNER)
    r1 = _upload(client, name="a.swf", seed="7")
    first = deadlines()
    token = csrf_from(client, "/about")
    trace_id = r1.headers["location"].rsplit("/", 1)[1]
    client.post(f"/catalog/traces/{trace_id}/delete", data={"csrf_token": token})
    _upload(client, name="b.swf", seed="7")
    assert deadlines() == first and first


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OWNER, Role.AUDITOR])
def test_trace_import_only_planner(client: TestClient, role: Role) -> None:
    as_role(client, role)
    assert client.get("/catalog/traces/import").status_code == 403
    token = csrf_from(client, "/about")
    response = client.post(
        "/catalog/traces/import",
        data={"csrf_token": token},
        files={"file": ("x.swf", b"1")},
    )
    assert response.status_code == 403


def test_trace_delete_removes_jobs(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    location = _upload(client).headers["location"]
    trace_id = location.rsplit("/", 1)[1]
    token = csrf_from(client, "/about")
    client.post(f"/catalog/traces/{trace_id}/delete", data={"csrf_token": token})
    assert "Всего: 0" in client.get("/catalog/jobs").text


def test_scanned_datasets_searchable_by_type_size_and_access_date(client: TestClient) -> None:
    from app.catalog.models import Source
    from app.core.crypto import get_crypto
    from app.inventory import service
    from app.inventory.scan import scan_source

    root = DATASETS_ROOT / "search"
    root.mkdir(exist_ok=True)
    (root / "big.parquet").write_bytes(b"x" * (3 * 1024 * 1024))
    (root / "small.csv").write_text("tiny")
    as_role(client, Role.PLANNER)

    @with_session
    async def scan(s: Any) -> None:
        src = Source(
            name="search", kind="fs", params_encrypted=get_crypto().encrypt_json({"path": "search"})
        )
        s.add(src)
        await s.flush()

        class Silent:
            async def update(self, *a: Any, **k: Any) -> None: ...

        await scan_source(s, src, service.build_connector(src), Silent())

    scan()
    assert "Всего: 2" in client.get("/catalog/datasets").text
    by_type = client.get("/catalog/datasets?type=parquet").text
    assert "big.parquet" in by_type and "small.csv" not in by_type
    by_size = client.get("/catalog/datasets?size_min=1").text
    assert "big.parquet" in by_size and "small.csv" not in by_size
    assert "small.csv" in client.get("/catalog/datasets?size_max=1&sort=size_bytes").text
    assert "Всего: 2" in client.get("/catalog/datasets?accessed_after=2000-01-01").text
    assert "Всего: 0" in client.get("/catalog/datasets?accessed_before=2000-01-01").text
