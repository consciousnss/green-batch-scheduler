"""Обход всех маршрутов приложения: защита входом и CSRF не зависит от конкретного модуля (R20)."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.deps import PUBLIC_PATHS
from app.auth.models import Role
from app.main import create_app
from tests.web.helpers import login, make_user


def _routes() -> list[tuple[str, str]]:
    """Все пары (метод, путь) из схемы OpenAPI; параметры пути заменяются на «1»."""
    result: set[tuple[str, str]] = set()
    for path, operations in create_app().openapi()["paths"].items():
        for method in operations:
            result.add((method.upper(), re.sub(r"\{[^}]+\}", "1", path)))
    return sorted(result)


ROUTES = [(m, p) for m, p in _routes() if p not in PUBLIC_PATHS]


def test_sweep_sees_the_whole_application() -> None:
    assert len(ROUTES) > 40
    assert {"/backups", "/lifecycle", "/reports", "/costs"} <= {p for _, p in ROUTES}


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_anonymous_access_is_refused(method: str, path: str) -> None:
    client = TestClient(create_app(), raise_server_exceptions=False)
    response = client.request(method, path, follow_redirects=False)
    assert response.status_code in (303, 401), f"{method} {path} → {response.status_code}"


POST_ROUTES = [(m, p) for m, p in ROUTES if m in ("POST", "PUT", "PATCH", "DELETE")]


@pytest.mark.parametrize(("method", "path"), POST_ROUTES)
def test_state_changing_requests_need_csrf(method: str, path: str) -> None:
    client = TestClient(create_app(), raise_server_exceptions=False)
    make_user("root", Role.ADMIN)
    assert login(client, "root") == 303
    if path == "/logout":
        pytest.skip("выход разрешён без эффекта на данные")
    response = client.request(method, path, data={}, follow_redirects=False)
    assert response.status_code == 403, f"{method} {path} → {response.status_code}"


def test_templates_do_not_disable_escaping() -> None:
    bad: list[str] = []
    for template in Path("app").rglob("*.html"):
        text = template.read_text(encoding="utf-8")
        if re.search(r"\|\s*safe\b|autoescape\s+false|\|\s*raw\b", text):
            bad.append(str(template))
    assert not bad, f"Экранирование отключено в: {bad}"
