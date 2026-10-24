import pytest
from fastapi.testclient import TestClient

from app.auth.deps import require_login
from app.core.config import get_settings
from app.core.errors import NotFound
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def test_index_requires_login(client: TestClient) -> None:
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_health_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": True, "redis": True}


def test_health_degraded_when_redis_down(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()
    try:
        response = client.get("/health")
    finally:
        get_settings.cache_clear()
    assert response.status_code == 503
    assert response.json()["redis"] is False


def test_404_page_is_html(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert "Страница не найдена" in response.text


def test_404_htmx_returns_toast(client: TestClient) -> None:
    response = client.get("/nope", headers={"HX-Request": "true"})
    assert response.status_code == 404
    assert response.headers["HX-Retarget"] == "#toasts"
    assert "alert" in response.text


def test_app_error_and_unhandled_error() -> None:
    app = create_app()
    app.dependency_overrides[require_login] = lambda: None  # проверяем только обработчики ошибок

    @app.get("/_not_found")
    async def _nf() -> None:
        raise NotFound("Датасет не найден")

    @app.get("/_boom")
    async def _boom() -> None:
        raise RuntimeError("secret internals")

    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/_not_found")
    assert r.status_code == 404 and "Датасет не найден" in r.text
    r = c.get("/_boom")
    assert r.status_code == 500
    assert "secret internals" not in r.text
