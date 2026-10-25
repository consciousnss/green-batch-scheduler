import re

import pytest
from fastapi.testclient import TestClient

from app.auth.models import Role
from app.main import create_app
from tests.web.helpers import csrf_from, login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def as_role(client: TestClient, role: Role, name: str | None = None) -> int:
    login_name = name or role.value
    uid = make_user(login_name, role)
    assert login(client, login_name) == 303
    return uid


VIEW = {
    "datasets": set(Role),
    "jobs": set(Role),
    "sources": {Role.PLANNER, Role.ADMIN, Role.AUDITOR},
    "traces": {Role.PLANNER, Role.ADMIN, Role.AUDITOR},
    "node-profiles": {Role.PLANNER, Role.AUDITOR},
    "tariffs": {Role.PLANNER, Role.AUDITOR},
    "metrics": {Role.PLANNER, Role.AUDITOR},
    "storage-profiles": {Role.PLANNER, Role.AUDITOR},
}


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("entity", list(VIEW))
def test_view_rbac_matrix(client: TestClient, role: Role, entity: str) -> None:
    as_role(client, role)
    response = client.get(f"/catalog/{entity}")
    assert response.status_code == (200 if role in VIEW[entity] else 403)


EDIT = {
    "datasets": {Role.PLANNER, Role.OWNER},
    "jobs": {Role.PLANNER, Role.OWNER},
    "node-profiles": {Role.PLANNER},
    "tariffs": {Role.PLANNER},
    "metrics": {Role.PLANNER},
    "storage-profiles": {Role.PLANNER},
}


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("entity", list(EDIT))
def test_edit_rbac_matrix(client: TestClient, role: Role, entity: str) -> None:
    as_role(client, role)
    token = csrf_from(client, "/about")
    assert client.get(f"/catalog/{entity}/new").status_code == (
        200 if role in EDIT[entity] else 403
    )
    response = client.post(f"/catalog/{entity}", data={"csrf_token": token}, follow_redirects=False)
    assert response.status_code != 303  # пустая форма никогда не создаёт запись
    if role not in EDIT[entity]:
        assert response.status_code == 403


def test_unknown_entity_is_404(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    assert client.get("/catalog/nothing").status_code == 404


def _first_id(client: TestClient, entity: str) -> int:
    match = re.search(rf"/catalog/{entity}/(\d+)/edit", client.get(f"/catalog/{entity}").text)
    assert match
    return int(match.group(1))


def _create(client: TestClient, **data: str) -> int:
    token = csrf_from(client, "/catalog/datasets/new")
    response = client.post(
        "/catalog/datasets",
        data={"csrf_token": token, "path": "/d/x", "size_bytes": "5", **data},
        follow_redirects=False,
    )
    return int(response.status_code)


def test_owner_creates_and_sees_only_own(client: TestClient) -> None:
    other = TestClient(create_app(), raise_server_exceptions=False)
    as_role(client, Role.OWNER, "alice")
    as_role(other, Role.OWNER, "bob")
    assert _create(client, name="alice-data") == 303
    assert _create(other, name="bob-data") == 303
    page = client.get("/catalog/datasets").text
    assert "alice-data" in page and "bob-data" not in page
    # чужую запись нельзя ни открыть, ни удалить
    bob_id = _first_id(other, "datasets")
    assert client.get(f"/catalog/datasets/{bob_id}/edit").status_code == 403
    token = csrf_from(client, "/about")
    assert (
        client.post(f"/catalog/datasets/{bob_id}/delete", data={"csrf_token": token}).status_code
        == 403
    )


def test_form_error_keeps_input_and_shows_message(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    token = csrf_from(client, "/catalog/datasets/new")
    response = client.post(
        "/catalog/datasets",
        data={"csrf_token": token, "name": "keep-me", "path": "/p", "size_bytes": "oops"},
    )
    assert response.status_code == 422
    assert "должно быть целым числом" in response.text
    assert 'value="keep-me"' in response.text


def test_edit_and_delete_flow(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    assert _create(client, name="first") == 303
    item = _first_id(client, "datasets")
    token = csrf_from(client, f"/catalog/datasets/{item}/edit")
    response = client.post(
        f"/catalog/datasets/{item}",
        data={"csrf_token": token, "name": "second", "path": "/d/x", "size_bytes": "9"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "second" in client.get("/catalog/datasets").text
    client.post(f"/catalog/datasets/{item}/delete", data={"csrf_token": token})
    assert "second" not in client.get("/catalog/datasets").text


def test_htmx_returns_partial_and_full_page_otherwise(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    _create(client, name="zeta")
    full = client.get("/catalog/datasets?q=zeta")
    partial = client.get("/catalog/datasets?q=zeta", headers={"HX-Request": "true"})
    restore = client.get(
        "/catalog/datasets", headers={"HX-Request": "true", "HX-History-Restore-Request": "true"}
    )
    assert "<html" in full.text and "<html" not in partial.text
    assert 'id="table"' in partial.text and "zeta" in partial.text
    assert "<html" in restore.text


def test_sorting_links_and_xss(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    _create(client, name="<img src=x onerror=alert(1)>")
    html = client.get("/catalog/datasets?sort=name&dir=desc").text
    assert "<img src=x" not in html
    assert "&lt;img src=x" in html
    assert "▼" in html


def test_changes_are_audited(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    _create(client, name="audited")
    auditor = TestClient(create_app(), raise_server_exceptions=False)
    as_role(auditor, Role.AUDITOR)
    page = auditor.get("/audit?tab=changes").text
    assert "catalog.datasets" in page and "audited" in page


def test_tariff_form_roundtrip(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    token = csrf_from(client, "/catalog/tariffs/new")
    response = client.post(
        "/catalog/tariffs",
        data={
            "csrf_token": token,
            "name": "день-ночь",
            "zones": "ночь; 0; 7; 3.5\nдень; 7; 24; 6",
            "co2_kg_per_kwh": "0.4",
            "source": "ТЕСТ",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    item = _first_id(client, "tariffs")
    form = client.get(f"/catalog/tariffs/{item}/edit").text
    assert "ночь; 0; 7; 3.5" in form


def test_metric_weight_edit_is_validated_and_audited(client: TestClient) -> None:
    as_role(client, Role.PLANNER)
    token = csrf_from(client, "/catalog/metrics/new")
    data = {
        "csrf_token": token,
        "code": "c_test",
        "group": "A",
        "title": "Проверочная метрика",
        "x_good": "1",
        "x_bad": "1",
        "weight": "2",
        "weight_source": "ТЕСТ",
    }
    same = client.post("/catalog/metrics", data=data)
    assert same.status_code == 422 and "должны различаться" in same.text
    data["x_bad"] = "5"
    assert client.post("/catalog/metrics", data=data, follow_redirects=False).status_code == 303
    item = _first_id(client, "metrics")
    data["weight"] = "3"
    updated = client.post(f"/catalog/metrics/{item}", data=data, follow_redirects=False)
    assert updated.status_code == 303
    auditor = TestClient(create_app(), raise_server_exceptions=False)
    as_role(auditor, Role.AUDITOR)
    page = auditor.get("/audit?tab=changes").text
    assert "eco.metric_defs" in page and "weight" in page
