import json
import re
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from app.auth import seed
from app.auth.models import Role
from app.core.config import get_settings
from app.experiments import tasks
from app.main import create_app
from tests.conftest import run
from tests.experiments.test_service import Progress, _create, _execute, _prepare
from tests.web.helpers import csrf_from, login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def as_role(client: TestClient, role: Role) -> None:
    make_user(role.value, role)
    assert login(client, role.value) == 303


@pytest.fixture
def ids() -> dict[str, int]:
    run(seed.seed_catalog())
    return _prepare()


@pytest.mark.parametrize(
    ("role", "list_status", "new_status"),
    [
        (Role.PLANNER, 200, 200),
        (Role.ADMIN, 200, 403),
        (Role.AUDITOR, 200, 403),
        (Role.OWNER, 403, 403),
    ],
)
def test_rbac_matrix(client: TestClient, role: Role, list_status: int, new_status: int) -> None:
    as_role(client, role)
    assert client.get("/experiments").status_code == list_status
    assert client.get("/experiments/new").status_code == new_status


def test_menu_item_is_role_dependent(client: TestClient) -> None:
    as_role(client, Role.AUDITOR)
    assert "/experiments" in client.get("/").text


def test_viewers_cannot_start_experiments(client: TestClient, ids: dict[str, int]) -> None:
    as_role(client, Role.AUDITOR)
    token = csrf_from(client, "/experiments")
    response = client.post("/experiments", data={"csrf_token": token}, follow_redirects=False)
    assert response.status_code == 403


def test_create_enqueues_task_and_locks(
    client: TestClient, ids: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    as_role(client, Role.PLANNER)
    queued: list[tuple[int, int | None]] = []

    def fake_delay(experiment_id: int, actor_id: int | None = None) -> Any:
        queued.append((experiment_id, actor_id))
        return SimpleNamespace(id="task-1")

    monkeypatch.setattr(tasks.run_experiment_task, "delay", fake_delay)
    token = csrf_from(client, "/experiments/new")
    data = {
        "csrf_token": token,
        "name": "проба",
        "trace_id": ids["trace_id"],
        "node_profile_id": ids["node_profile_id"],
        "tariff_id": ids["tariff_id"],
        "node_count": 4,
        "pue": 1.4,
        "seed": 5,
        "strategies": ["S0", "S2"],
    }
    response = client.post("/experiments", data=data, follow_redirects=False)
    assert response.status_code == 303 and queued
    location = response.headers["location"]
    page = client.get(location)
    assert page.status_code == 200 and "проба" in page.text and "Ожидание запуска" in page.text
    redis = Redis.from_url(get_settings().redis_url)
    try:
        assert redis.exists(tasks.lock_key(queued[0][0])) == 1
        redis.delete(tasks.lock_key(queued[0][0]))
    finally:
        redis.close()


def test_invalid_form_shows_message_and_keeps_values(
    client: TestClient, ids: dict[str, int]
) -> None:
    as_role(client, Role.PLANNER)
    token = csrf_from(client, "/experiments/new")
    response = client.post(
        "/experiments",
        data={"csrf_token": token, "name": "x", "node_count": 0, "trace_id": ids["trace_id"]},
    )
    assert response.status_code == 422 and "Проверьте форму" in response.text


def test_finished_experiment_page_has_table_recommendations_and_chart_data(
    client: TestClient, ids: dict[str, int]
) -> None:
    experiment_id = _create(ids)
    _execute(experiment_id, Progress())
    for role in (Role.PLANNER, Role.ADMIN, Role.AUDITOR):
        as_role(client, role)
        page = client.get(f"/experiments/{experiment_id}")
        assert page.status_code == 200
        assert "Сравнение стратегий" in page.text and "Индекс экологичности" in page.text
        match = re.search(
            r'id="chart-data" type="application/json">(.*?)</script>', page.text, re.S
        )
        assert match
        chart = json.loads(match.group(1))
        assert chart["codes"] == ["S0", "S1", "S2", "S3", "S4"]
        assert all(len(chart["power"][c]) == 1000 for c in chart["codes"])
        client.get("/logout")


def test_progress_fragment_refreshes_page_when_finished(
    client: TestClient, ids: dict[str, int]
) -> None:
    experiment_id = _create(ids)
    as_role(client, Role.PLANNER)
    pending = client.get(f"/experiments/{experiment_id}/progress")
    assert pending.status_code == 200 and "HX-Refresh" not in pending.headers
    assert 'hx-trigger="every 1s"' in pending.text
    _execute(experiment_id, Progress())
    assert client.get(f"/experiments/{experiment_id}/progress").headers["HX-Refresh"] == "true"


def test_missing_experiment_is_404(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    assert client.get("/experiments/9999").status_code == 404


def test_copy_prefills_form(client: TestClient, ids: dict[str, int]) -> None:
    experiment_id = _create(ids)
    as_role(client, Role.PLANNER)
    page = client.get(f"/experiments/new?copy_of={experiment_id}")
    assert page.status_code == 200 and "(повтор)" in page.text and 'value="5"' in page.text


def test_sensitivity_block_and_csv_exports(client: TestClient, ids: dict[str, int]) -> None:
    experiment_id = _create(ids)
    _execute(experiment_id, Progress())
    as_role(client, Role.AUDITOR)
    page = client.get(f"/experiments/{experiment_id}").text
    assert "Чувствительность к весам" in page and "saveAsImage" in page
    for kind, marker in (("runs", "Индекс"), ("metrics", "c_energy"), ("sensitivity", "equal")):
        response = client.get(f"/experiments/{experiment_id}/export/{kind}.csv")
        assert response.status_code == 200
        assert response.content.startswith(b"\xef\xbb\xbf")
        assert marker in response.content.decode("utf-8-sig")
    assert client.get(f"/experiments/{experiment_id}/export/bogus.csv").status_code == 404


def test_exports_need_a_finished_experiment_and_a_staff_role(
    client: TestClient, ids: dict[str, int]
) -> None:
    from app.experiments.models import Experiment
    from tests.conftest import with_session

    experiment_id = _create(ids)

    @with_session
    async def pending(s: Any) -> None:
        (await s.get(Experiment, experiment_id)).status = "pending"
        await s.commit()

    pending()
    as_role(client, Role.PLANNER)
    assert client.get(f"/experiments/{experiment_id}/export/runs.csv").status_code == 409
    owner = TestClient(create_app(), raise_server_exceptions=False)
    as_role(owner, Role.OWNER)
    assert owner.get(f"/experiments/{experiment_id}/export/runs.csv").status_code == 403
