from typing import Any

from sqlalchemy import select

from app.toxicity.defaults import DEFAULT_GROUP_A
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
    assert [d.code for d in defs] == [d.code for d in DEFAULT_GROUP_A] and count == 9
    assert all("ЗАГЛУШКА" in d.weight_source for d in defs)
