from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth import seed
from app.auth.models import Role
from app.main import create_app
from tests.conftest import run
from tests.redundancy.test_service import CLOCK, _report, manifest  # noqa: F401  (фикстура)
from tests.web.helpers import csrf_from, login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def as_role(client: TestClient, role: Role) -> None:
    make_user(role.value, role)
    assert login(client, role.value) == 303


@pytest.fixture
def demo(manifest: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    run(seed.seed_catalog())
    return manifest


@pytest.mark.parametrize(
    ("role", "status"),
    [(Role.PLANNER, 200), (Role.ADMIN, 200), (Role.AUDITOR, 200), (Role.OWNER, 403)],
)
@pytest.mark.parametrize("path", ["/redundancy", "/costs"])
def test_view_rbac(
    client: TestClient, demo: dict[str, Any], role: Role, status: int, path: str
) -> None:
    as_role(client, role)
    assert client.get(path).status_code == status


def test_tabs_show_planted_findings(
    client: TestClient, demo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.redundancy.service.SystemClock", lambda: CLOCK)
    as_role(client, Role.PLANNER)
    assert "archive_old/sensors_2026_02.csv" in client.get("/redundancy?tab=duplicates").text
    assert "models/forecast_v3.pkl" in client.get("/redundancy?tab=versions").text
    assert "legacy/telemetry_2023.bin" in client.get("/redundancy?tab=dark").text
    quality = client.get("/redundancy?tab=quality").text
    assert "raw/empty.csv" in quality and "raw/from_future.csv" in quality
    assert "Входные данные заданий не назначены" in client.get("/redundancy?tab=repeats").text
    assert client.get("/redundancy?tab=bogus").status_code == 200  # неизвестная вкладка → первая


def test_costs_page_shows_rates_and_breakdown(client: TestClient, demo: dict[str, Any]) -> None:
    as_role(client, Role.AUDITOR)
    page = client.get("/costs").text
    assert "demo-storage" in page and "ЗАГЛУШКА" in page and "raw" in page


def _first_sha(client: TestClient) -> str:
    return _report().duplicates[0].sha256


def test_only_planner_decides_and_csrf_is_required(
    client: TestClient, demo: dict[str, Any]
) -> None:
    sha = _first_sha(client)
    as_role(client, Role.AUDITOR)
    token = csrf_from(client, "/redundancy")
    forbidden = client.post(
        f"/redundancy/duplicates/{sha}/decide", data={"csrf_token": token, "status": "confirmed"}
    )
    assert forbidden.status_code == 403
    planner = TestClient(create_app(), raise_server_exceptions=False)
    as_role(planner, Role.PLANNER)
    no_csrf = planner.post(f"/redundancy/duplicates/{sha}/decide", data={"status": "confirmed"})
    assert no_csrf.status_code == 403
    token = csrf_from(planner, "/redundancy")
    ok = planner.post(
        f"/redundancy/duplicates/{sha}/decide",
        data={"csrf_token": token, "status": "confirmed"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert "подтверждено" in planner.get("/redundancy").text
    bad = planner.post(
        f"/redundancy/duplicates/{'0' * 64}/decide",
        data={"csrf_token": token, "status": "confirmed"},
    )
    assert bad.status_code == 404


def test_decision_buttons_hidden_for_viewers(client: TestClient, demo: dict[str, Any]) -> None:
    as_role(client, Role.AUDITOR)
    assert "Подтвердить" not in client.get("/redundancy").text


def test_link_inputs_form(client: TestClient, demo: dict[str, Any]) -> None:
    as_role(client, Role.PLANNER)
    token = csrf_from(client, "/redundancy")
    response = client.post(
        "/redundancy/link-inputs",
        data={"csrf_token": token, "trace_id": 9999, "seed": 1, "repeat_share": 0.2},
    )
    assert response.status_code == 404
