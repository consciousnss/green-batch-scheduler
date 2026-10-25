from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select

from app.core.clock import FakeClock
from app.redundancy import service as redundancy
from app.reports import snapshots
from app.reports.models import Snapshot
from app.reports.tasks import snapshot_job
from app.toxicity.data_metrics import compute_group_b
from app.toxicity.service import seed_default_metrics
from tests.conftest import with_session
from tests.redundancy.test_service import CLOCK, NOW, _prepare

pytestmark = pytest.mark.usefixtures("manifest")


@pytest.fixture
def manifest() -> dict[str, Any]:
    @with_session
    async def seed(s: Any) -> None:
        await seed_default_metrics(s)
        await s.commit()

    seed()
    return _prepare()


@with_session
async def _take(s: Any, clock: FakeClock) -> datetime:
    ts = await snapshots.take_snapshot(s, clock)
    await s.commit()
    return ts


@with_session
async def _rows(s: Any) -> dict[str, Snapshot]:
    return {r.metric: r for r in await s.scalars(select(Snapshot))}


def test_snapshot_values_match_live_calculation() -> None:
    _take(CLOCK)
    rows = _rows()

    @with_session
    async def live(s: Any) -> dict[str, float]:
        report = await redundancy.build_report(s, CLOCK)
        return compute_group_b(report.data_stats())

    for code, value in live().items():
        assert rows[code].value == pytest.approx(value)
    assert rows["datasets"].value > 0
    assert rows["tox_data"].value == pytest.approx(1 - rows["index_data"].value)
    assert 0 <= rows["tox_data"].value <= 1


def test_same_timestamp_does_not_duplicate() -> None:
    _take(CLOCK)
    count = _rows()
    _take(CLOCK)

    @with_session
    async def total(s: Any) -> int:
        return int(await s.scalar(select(func.count(Snapshot.id))))

    assert total() == len(count)


def test_series_grow_with_time() -> None:
    clock = FakeClock(NOW)
    _take(clock)
    clock.advance(timedelta(days=1))
    _take(clock)

    @with_session
    async def series(s: Any) -> dict[str, list[tuple[datetime, float]]]:
        return await snapshots.load_series(s, ["datasets"])

    points = series()["datasets"]
    assert [p[0] for p in points] == [NOW, NOW + timedelta(days=1)]


def test_celery_job_uses_injected_clock() -> None:
    import asyncio

    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    assert asyncio.run(snapshot_job(clock)).startswith("2026-01-01")
    assert _rows()["datasets"].ts == datetime(2026, 1, 1, tzinfo=UTC)
