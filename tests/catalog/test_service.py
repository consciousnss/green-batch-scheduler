from datetime import UTC, datetime
from typing import Any

import pytest

from app.auth import service as auth_service
from app.auth.models import Role, User
from app.catalog import registry, service
from app.catalog.models import Dataset
from app.catalog.query import PAGE_SIZE, Page, TableParams
from app.catalog.schemas import format_zones, parse_zones, validate_zones
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from tests.conftest import with_session

MB = 1024**2


def _ds(
    name: str, size: int, owner: int | None, accessed: str | None = None, typ: str = "csv"
) -> Dataset:
    return Dataset(
        name=name,
        path=f"/data/{name}",
        type=typ,
        size_bytes=size,
        owner_id=owner,
        accessed_at=datetime.fromisoformat(accessed).replace(tzinfo=UTC) if accessed else None,
    )


async def _users(s: Any) -> tuple[User, User, User]:
    owner = await auth_service.create_user(s, "owner1", "password-1", Role.OWNER)
    other = await auth_service.create_user(s, "owner2", "password-1", Role.OWNER)
    planner = await auth_service.create_user(s, "plan", "password-1", Role.PLANNER)
    return owner, other, planner


@with_session
async def _list_scenario(s: Any) -> None:
    owner, other, planner = await _users(s)
    s.add_all(
        [
            _ds("alpha.csv", 5 * MB, owner.id, "2026-01-10"),
            _ds("beta.parquet", 50 * MB, owner.id, "2026-03-01", "parquet"),
            _ds("gamma.csv", 500 * MB, other.id, "2025-06-01"),
            _ds("delta.csv", 1, None, None),
        ]
    )
    await s.flush()
    spec = registry.DATASETS

    def p(**kw: Any) -> TableParams:
        return TableParams(**kw)

    def names(page: Page) -> list[str]:
        return [r.name for r in page.rows]

    page = await service.list_page(s, spec, planner, p(sort="size_bytes", direction="desc"))
    assert names(page) == ["gamma.csv", "beta.parquet", "alpha.csv", "delta.csv"]
    assert page.total == 4
    assert names(await service.list_page(s, spec, planner, p(q="BETA"))) == ["beta.parquet"]
    assert names(await service.list_page(s, spec, planner, p(filters={"type": "parq"}))) == [
        "beta.parquet"
    ]
    got = await service.list_page(
        s, spec, planner, p(filters={"size_min": "10", "size_max": "100"})
    )
    assert names(got) == ["beta.parquet"]
    got = await service.list_page(s, spec, planner, p(filters={"accessed_before": "2026-01-10"}))
    assert sorted(names(got)) == ["alpha.csv", "gamma.csv"]  # включая сам день
    got = await service.list_page(s, spec, planner, p(filters={"accessed_after": "2026-02-01"}))
    assert names(got) == ["beta.parquet"]
    # владелец видит только свои записи
    assert names(await service.list_page(s, spec, owner, p(sort="name"))) == [
        "alpha.csv",
        "beta.parquet",
    ]
    # логин владельца подставлен
    assert page.rows[1].owner_login == "owner1"
    # неизвестный столбец сортировки не ломает запрос
    assert (await service.list_page(s, spec, planner, p(sort="nope; drop table x"))).total == 4
    with pytest.raises(ValidationFailed):
        await service.list_page(s, spec, planner, p(filters={"size_min": "много"}))


def test_list_search_sort_filter_scope() -> None:
    _list_scenario()


@with_session
async def _pagination(s: Any) -> None:
    _, _, planner = await _users(s)
    s.add_all([_ds(f"f{i:03}", i, None) for i in range(PAGE_SIZE + 5)])
    await s.flush()
    first = await service.list_page(s, registry.DATASETS, planner, TableParams(sort="name"))
    second = await service.list_page(
        s, registry.DATASETS, planner, TableParams(sort="name", page=2)
    )
    assert len(first.rows) == PAGE_SIZE and len(second.rows) == 5
    assert first.pages == 2 and first.total == PAGE_SIZE + 5


def test_pagination() -> None:
    _pagination()


@with_session
async def _crud(s: Any) -> None:
    owner, other, planner = await _users(s)
    spec = registry.DATASETS
    form = {
        "name": "mine.csv",
        "path": "/x/mine.csv",
        "size_bytes": "10",
        "owner_id": str(other.id),
    }
    obj = await service.create_item(s, spec, owner, form)
    assert obj.owner_id == owner.id  # владелец нельзя подменить
    with pytest.raises(Forbidden):
        await service.update_item(s, spec, other, obj.id, {**form, "name": "hack"})
    with pytest.raises(Forbidden):
        await service.delete_item(s, spec, other, obj.id)
    await service.update_item(
        s, spec, owner, obj.id, {**form, "name": "renamed", "owner_id": "999"}
    )
    assert obj.name == "renamed" and obj.owner_id == owner.id
    await service.update_item(s, spec, planner, obj.id, {**form, "owner_id": str(other.id)})
    assert obj.owner_id == other.id  # planner может передать
    await service.delete_item(s, spec, planner, obj.id)
    with pytest.raises(NotFound):
        await service.get_item(s, spec, planner, obj.id)


def test_crud_and_ownership() -> None:
    _crud()


@with_session
async def _validation(s: Any, form: dict[str, str], message: str) -> None:
    _, _, planner = await _users(s)
    with pytest.raises(ValidationFailed) as exc:
        await service.create_item(s, registry.DATASETS, planner, form)
    assert message in exc.value.message


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"path": "/x", "size_bytes": "1"}, "Поле «Имя»: обязательное поле"),
        ({"name": "a", "path": "/x", "size_bytes": "abc"}, "должно быть целым числом"),
        ({"name": "a", "path": "/x", "size_bytes": "-5"}, "значение слишком мало"),
        ({"name": "a", "path": "/x", "size_bytes": "1", "sha256": "xyz"}, "неверный формат"),
        ({"name": "a", "path": "/x", "size_bytes": "1", "accessed_at": "вчера"}, "неверная дата"),
    ],
)
def test_validation_messages_are_russian(form: dict[str, str], message: str) -> None:
    _validation(form, message)


@with_session
async def _duplicate(s: Any) -> None:
    _, _, planner = await _users(s)
    form = {"name": "n", "path": "/same", "size_bytes": "1"}
    await service.create_item(s, registry.DATASETS, planner, form)
    profile = {
        "name": "p", "cores": "4", "p_idle_w": "10", "p_max_w": "20", "p_off_w": "1",
        "p_boot_w": "15", "boot_s": "60", "shutdown_s": "30", "source": "тест",
    }  # fmt: skip
    await service.create_item(s, registry.NODE_PROFILES, planner, profile)
    with pytest.raises(Conflict):
        await service.create_item(s, registry.NODE_PROFILES, planner, profile)


def test_unique_violation_is_conflict() -> None:
    _duplicate()


@with_session
async def _profile_rules(s: Any) -> None:
    _, _, planner = await _users(s)
    bad = {
        "name": "p", "cores": "4", "p_idle_w": "50", "p_max_w": "20", "p_off_w": "1",
        "p_boot_w": "15", "boot_s": "60", "shutdown_s": "30", "source": "тест",
    }  # fmt: skip
    with pytest.raises(ValidationFailed) as exc:
        await service.create_item(s, registry.NODE_PROFILES, planner, bad)
    assert "P выкл ≤ P простоя ≤ P максимум" in exc.value.message
    with pytest.raises(ValidationFailed):
        await service.create_item(
            s, registry.NODE_PROFILES, planner, {**bad, "p_idle_w": "5", "source": ""}
        )


def test_node_profile_rules() -> None:
    _profile_rules()


def test_zones_parsing_and_validation() -> None:
    zones = validate_zones(parse_zones("день; 7; 23; 6,5\nночь; 0; 7; 3.5\nночь2; 23; 24; 3.5"))
    assert [z["name"] for z in zones] == ["ночь", "день", "ночь2"]
    assert zones[1]["rub_per_kwh"] == 6.5
    assert parse_zones(format_zones(zones)) == zones
    for bad in (
        "а; 0; 12; 1",
        "а; 0; 12; 1\nб; 13; 24; 1",
        "а; 0; 24",
        "а; x; 24; 1",
        "а; 0; 24; -1",
    ):
        with pytest.raises(ValueError):
            validate_zones(parse_zones(bad))
