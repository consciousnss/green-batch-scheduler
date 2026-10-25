from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.models import Role
from app.catalog.models import Dataset
from app.core.config import get_settings
from app.lifecycle import tasks
from app.lifecycle.models import DeletionRequest, RetentionRule
from app.main import create_app
from tests.conftest import DATASETS_ROOT, run, with_session
from tests.lifecycle.test_service import ids  # noqa: F401  (фикстура)
from tests.web.helpers import csrf_from, login, make_user


def client_as(login_: str) -> TestClient:
    client = TestClient(create_app(), raise_server_exceptions=False)
    assert login(client, login_) == 303
    return client


@pytest.fixture
def clients(ids: dict[str, int]) -> dict[str, TestClient]:  # noqa: F811
    return {name: client_as(name) for name in ("owner1", "planner1", "planner2", "admin1")}


def post(client: TestClient, path: str, **data: str) -> Any:
    token = csrf_from(client, "/lifecycle")
    return client.post(path, data={"csrf_token": token, **data}, follow_redirects=False)


def test_page_is_open_to_everyone_but_owner_does_not_see_rules(
    clients: dict[str, TestClient],
) -> None:
    for name, client in clients.items():
        assert client.get("/lifecycle").status_code == 200, name
    assert "Правила хранения" not in clients["owner1"].get("/lifecycle").text
    assert "Правила хранения" in clients["planner1"].get("/lifecycle").text


def test_auditor_is_read_only() -> None:
    make_user("auditor", Role.AUDITOR)
    client = client_as("auditor")
    assert client.get("/lifecycle").status_code == 200
    assert (
        post(client, "/lifecycle/rules", category="x", keep_days="1", action="delete").status_code
        == 403
    )
    assert post(client, "/lifecycle/requests", dataset_id="1", action="delete").status_code == 403


def test_rules_are_planner_only(clients: dict[str, TestClient]) -> None:
    data = {"category": "logs", "keep_days": "30", "action": "delete"}
    assert post(clients["admin1"], "/lifecycle/rules", **data).status_code == 403
    assert post(clients["owner1"], "/lifecycle/rules", **data).status_code == 403
    assert post(clients["planner1"], "/lifecycle/rules", **data).status_code == 303
    assert post(clients["planner1"], "/lifecycle/rules", **data).status_code == 409
    assert (
        post(clients["planner1"], "/lifecycle/rules", **{**data, "keep_days": "x"}).status_code
        == 422
    )


def test_csrf_is_required(clients: dict[str, TestClient]) -> None:
    response = clients["planner1"].post("/lifecycle/rules", data={"category": "a"})
    assert response.status_code == 403


def test_full_flow_through_ui(clients: dict[str, TestClient], ids: dict[str, int]) -> None:  # noqa: F811
    get_settings.cache_clear()
    response = post(
        clients["planner1"],
        "/lifecycle/requests",
        dataset_id=str(ids["logs/old.log"]),
        action="delete",
        reason="устарел",
    )
    assert response.status_code == 303

    request_id = _first_request_id()
    path = f"/lifecycle/requests/{request_id}"
    assert post(clients["planner1"], f"{path}/approve").status_code == 403  # автор
    assert post(clients["admin1"], f"{path}/execute").status_code == 409  # не подтверждена
    assert post(clients["planner2"], f"{path}/approve").status_code == 303
    assert post(clients["planner2"], f"{path}/execute").status_code == 403  # не администратор
    assert (DATASETS_ROOT / "lc" / "logs" / "old.log").exists()
    assert "Исполнить" in clients["admin1"].get("/lifecycle").text


@with_session
async def _first_request_id(s: Any) -> int:
    row = await s.scalar(select(DeletionRequest).order_by(DeletionRequest.id))
    return int(row.id)


def test_owner_sees_only_own_requests(clients: dict[str, TestClient], ids: dict[str, int]) -> None:  # noqa: F811
    post(
        clients["owner1"], "/lifecycle/requests", dataset_id=str(ids["raw/x.csv"]), action="archive"
    )
    post(
        clients["planner1"],
        "/lifecycle/requests",
        dataset_id=str(ids["logs/old.log"]),
        action="delete",
    )
    page = clients["owner1"].get("/lifecycle").text
    assert "raw/x.csv" in page and "logs/old.log" not in page
    assert (
        post(
            clients["owner1"],
            "/lifecycle/requests",
            dataset_id=str(ids["logs/new.log"]),
            action="delete",
        ).status_code
        == 404
    )


def test_bad_dataset_id_is_a_validation_error(clients: dict[str, TestClient]) -> None:
    assert (
        post(
            clients["planner1"], "/lifecycle/requests", dataset_id="abc", action="delete"
        ).status_code
        == 422
    )


def test_run_button_and_celery_job(clients: dict[str, TestClient], ids: dict[str, int]) -> None:  # noqa: F811
    assert (
        post(
            clients["planner1"],
            "/lifecycle/rules",
            category="logs",
            keep_days="1",
            action="archive",
        ).status_code
        == 303
    )
    assert post(clients["owner1"], "/lifecycle/run").status_code == 403
    assert post(clients["planner1"], "/lifecycle/run").status_code == 303

    @with_session
    async def statuses(s: Any) -> set[str]:
        return {
            d.status for d in await s.scalars(select(Dataset).where(Dataset.category == "logs"))
        }

    assert "archived" in statuses()
    assert run(tasks.evaluate_job()) == {"archived": 0, "requested": 0}

    @with_session
    async def rules(s: Any) -> int:
        return len(list(await s.scalars(select(RetentionRule))))

    assert rules() == 1
