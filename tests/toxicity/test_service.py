from typing import Any

from sqlalchemy import select

from app.toxicity.defaults import ALL_DEFAULTS
from app.toxicity.models import MetricDefRow
from app.toxicity.service import load_definitions, seed_default_metrics
from tests.conftest import with_session


@with_session
async def _seed_twice_and_load(s: Any) -> tuple[bool, bool, list[Any], int]:
    first = await seed_default_metrics(s)
    await s.flush()
    second = await seed_default_metrics(s)
    defs = await load_definitions(s)
    count = len((await s.scalars(select(MetricDefRow))).all())
    return first, second, defs, count


def test_default_metrics_seeded_once_and_loaded_in_order() -> None:
    first, second, defs, count = _seed_twice_and_load()
    assert first is True and second is False
    assert [d.code for d in defs] == [d.code for d in ALL_DEFAULTS] and count == 17
    assert all("ЗАГЛУШКА" in d.weight_source for d in defs)


@with_session
async def _remove_one_and_reseed(s: Any) -> tuple[bool, int]:
    from sqlalchemy import delete

    await seed_default_metrics(s)
    await s.flush()
    await s.execute(delete(MetricDefRow).where(MetricDefRow.code == "d_dark_share"))
    added = await seed_default_metrics(s)
    await s.flush()
    return added, len((await s.scalars(select(MetricDefRow))).all())


def test_seeding_adds_only_missing_codes() -> None:
    added, count = _remove_one_and_reseed()
    assert added is True and count == 17
