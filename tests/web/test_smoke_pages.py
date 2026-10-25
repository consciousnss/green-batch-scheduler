"""Обход всех пунктов меню под каждой ролью: ни одна страница не отвечает 500."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth import seed
from app.auth.models import Role
from app.main import create_app
from app.web.menu import MENU
from tests.conftest import run
from tests.redundancy.test_service import manifest  # noqa: F401  (фикстура)
from tests.web.helpers import login, make_user

EXTRA = (
    "/redundancy?tab=duplicates",
    "/redundancy?tab=versions",
    "/redundancy?tab=dark",
    "/redundancy?tab=repeats",
    "/redundancy?tab=quality",
    "/experiments/new",
    "/catalog/datasets?q=nothing",
    "/catalog/datasets?page=999",
    "/experiments/999999",
    "/catalog/datasets/999999",
    "/no-such-page",
)
PATHS = [item.href for item in MENU] + list(EXTRA)


def allowed(role: Role, path: str) -> bool | None:
    """True — страница обязана открыться; None — допустимы и 200, и 403/404."""
    for item in MENU:
        if item.href == path:
            return item.roles is None or role in item.roles
    return None


def check(client: TestClient, role: Role) -> None:
    for path in PATHS:
        status = client.get(path).status_code
        assert status < 500, f"{role.value}: {path} → {status}"
        expected = allowed(role, path)
        if expected is True:
            assert status == 200, f"{role.value}: {path} → {status}"
        elif expected is False:
            assert status == 403, f"{role.value}: {path} → {status}"


@pytest.mark.parametrize("role", list(Role))
def test_menu_pages_on_empty_database(role: Role) -> None:
    client = TestClient(create_app(), raise_server_exceptions=False)
    make_user(role.value, role)
    assert login(client, role.value) == 303
    check(client, role)


@pytest.mark.parametrize("role", list(Role))
def test_menu_pages_on_seeded_database(role: Role, manifest: dict[str, Any]) -> None:  # noqa: F811
    run(seed.seed_catalog())
    client = TestClient(create_app(), raise_server_exceptions=False)
    make_user(role.value, role)
    assert login(client, role.value) == 303
    check(client, role)


def test_costs_without_storage_profile_shows_hint() -> None:
    client = TestClient(create_app(), raise_server_exceptions=False)
    make_user("planner", Role.PLANNER)
    assert login(client, "planner") == 303
    page = client.get("/costs").text
    assert "Профили хранилища" in page
