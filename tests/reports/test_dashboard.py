from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis as SyncRedis
from sqlalchemy import select

from app.auth import seed
from app.auth.models import Role
from app.catalog.models import Dataset
from app.core.config import get_settings
from app.main import create_app
from app.reports.models import Snapshot
from tests.conftest import run, with_session
from tests.redundancy.test_service import manifest  # noqa: F401  (фикстура)
from tests.web.helpers import csrf_from, login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def as_role(client: TestClient, role: Role, name: str | None = None) -> None:
    make_user(name or role.value, role)
    assert login(client, name or role.value) == 303


def flush_cache() -> None:
    redis = SyncRedis.from_url(get_settings().redis_url)
    for key in redis.scan_iter("dash:summary:*"):
        redis.delete(key)
    redis.close()


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    flush_cache()


@pytest.mark.parametrize("role", list(Role))
def test_empty_database_renders_with_hints(client: TestClient, role: Role) -> None:
    as_role(client, role)
    response = client.get("/")
    assert response.status_code == 200
    assert "Датасетов пока нет" in response.text


def test_dashboard_shows_counts_and_charts(client: TestClient, manifest: dict[str, Any]) -> None:  # noqa: F811
    run(seed.seed_catalog())
    as_role(client, Role.AUDITOR)
    page = client.get("/").text
    assert "Индекс экологичности данных" in page
    assert "ch-category" in page and "ch-size" in page and "ch-age" in page
    assert "Завершённых экспериментов пока нет" in page
    assert "Снимков показателей пока нет" in page


def test_owner_sees_only_own_data(client: TestClient, manifest: dict[str, Any]) -> None:  # noqa: F811
    @with_session
    async def assign(s: Any, owner_id: int) -> int:
        rows = (await s.scalars(select(Dataset).order_by(Dataset.id).limit(3))).all()
        for d in rows:
            d.owner_id = owner_id
        await s.commit()
        return len(rows)

    owner_id = make_user("alice", Role.OWNER)
    assert assign(owner_id) == 3
    assert login(client, "alice") == 303
    page = client.get("/").text
    assert "Мои данные и задания" in page
    assert "Индекс экологичности данных" not in page
    assert "Пользователи" not in page
    assert '"datasets": 3' in page.replace("&#34;", '"')


def test_summary_is_cached_until_snapshot(client: TestClient, manifest: dict[str, Any]) -> None:  # noqa: F811
    as_role(client, Role.PLANNER)
    first = client.get("/").text

    @with_session
    async def drop_all(s: Any) -> None:
        for d in await s.scalars(select(Dataset)):
            await s.delete(d)
        await s.commit()

    drop_all()
    assert client.get("/").text == first  # из кэша
    token = csrf_from(client, "/")
    response = client.post(
        "/dashboard/snapshot", data={"csrf_token": token}, follow_redirects=False
    )
    assert response.status_code == 303
    assert "Датасетов пока нет" in client.get("/").text


def test_snapshot_button_is_planner_only_and_needs_csrf(client: TestClient) -> None:
    as_role(client, Role.AUDITOR)
    token = csrf_from(client, "/")
    assert client.post("/dashboard/snapshot", data={"csrf_token": token}).status_code == 403
    assert "/dashboard/snapshot" not in client.get("/").text

    planner = TestClient(create_app(), raise_server_exceptions=False)
    as_role(planner, Role.PLANNER)
    assert planner.post("/dashboard/snapshot", data={}).status_code == 403  # без CSRF


def test_trends_appear_after_two_snapshots(client: TestClient) -> None:
    as_role(client, Role.ADMIN)
    for _ in range(2):
        token = csrf_from(client, "/")
        client.post("/dashboard/snapshot", data={"csrf_token": token}, follow_redirects=False)

    @with_session
    async def count(s: Any) -> int:
        return len((await s.scalars(select(Snapshot))).all())

    assert count() > 0
    assert "ch-trend-0" in client.get("/").text
