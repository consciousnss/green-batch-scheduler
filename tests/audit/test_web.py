import pytest
from fastapi.testclient import TestClient

from app.auth.models import Role
from app.main import create_app
from tests.web.helpers import csrf_from, login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def test_role_change_is_in_change_log(client: TestClient) -> None:
    make_user("boss", Role.ADMIN)
    bob = make_user("bob", Role.OWNER)
    make_user("eve", Role.AUDITOR)
    assert login(client, "boss") == 303
    response = client.post(
        f"/admin/users/{bob}/role",
        data={"role": "planner", "csrf_token": csrf_from(client, "/admin/users")},
        follow_redirects=False,
    )
    assert response.status_code == 303

    auditor = TestClient(create_app(), raise_server_exceptions=False)
    assert login(auditor, "eve") == 303
    page = auditor.get("/audit?tab=changes").text
    assert f"auth.users #{bob}" in page
    assert "owner → planner" in page
    assert "boss" in page  # кто изменил


def test_access_log_records_requests(client: TestClient) -> None:
    make_user("eve", Role.AUDITOR)
    assert login(client, "eve") == 303
    client.get("/about")
    client.get("/nope")
    page = client.get("/audit?tab=access").text
    assert "/about" in page
    assert "/nope" in page and "404" in page
    assert "eve" in page


def test_health_is_not_logged(client: TestClient) -> None:
    make_user("eve", Role.AUDITOR)
    client.get("/health")
    assert login(client, "eve") == 303
    assert "/health" not in client.get("/audit?tab=access").text
