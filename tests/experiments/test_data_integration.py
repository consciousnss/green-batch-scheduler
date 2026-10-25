"""Эксперимент учитывает состояние данных (группа B) и повторные вычисления."""

from typing import Any

import pytest
from sqlalchemy import select

from app.auth import seed
from app.experiments import service
from app.experiments.models import Experiment, Run, RunMetric
from app.redundancy import service as redundancy
from app.toxicity.models import Recommendation
from tests.conftest import run, with_session
from tests.experiments.test_service import Progress, _create, _prepare
from tests.redundancy.test_service import CLOCK
from tests.redundancy.test_service import _prepare as prepare_datasets


@pytest.fixture
def setup() -> dict[str, int]:
    prepare_datasets()
    run(seed.seed_catalog())
    return _prepare()


@with_session
async def _link(s: Any, trace_id: int) -> int:
    return await redundancy.link_inputs(s, trace_id, seed=3, repeat_share=0.5, clock=CLOCK)


@with_session
async def _execute(s: Any, experiment_id: int) -> None:
    await service.execute(s, experiment_id, Progress(), CLOCK)


@with_session
async def _result(s: Any, experiment_id: int) -> dict[str, Any]:
    exp = await s.get(Experiment, experiment_id)
    runs = (
        await s.scalars(select(Run).where(Run.experiment_id == experiment_id).order_by(Run.id))
    ).all()
    metrics = {
        (r.strategy, m.metric): m.value
        for r in runs
        for m in await s.scalars(select(RunMetric).where(RunMetric.run_id == r.id))
    }
    recs = (
        await s.scalars(select(Recommendation).where(Recommendation.experiment_id == experiment_id))
    ).all()
    return {"exp": exp, "runs": runs, "metrics": metrics, "recs": recs}


def test_group_b_and_repeats_enter_the_index(setup: dict[str, int]) -> None:
    _link(setup["trace_id"])
    experiment_id = _create(setup)
    _execute(experiment_id)
    r = _result(experiment_id)
    assert r["exp"].status == "done" and r["exp"].data_stats["duplicate_bytes"] > 0
    assert len(r["metrics"]) == 5 * 15
    assert 0 < r["metrics"][("S0", "c_redundant_energy")] < 1
    assert r["metrics"][("S0", "d_dup_share")] == r["metrics"][("S3", "d_dup_share")] > 0
    run0 = r["runs"][0]
    assert run0.details["w_data"] == pytest.approx(0.3) and run0.details["tox_data"] is not None
    assert run0.toxicity == pytest.approx(
        0.7 * run0.details["tox_compute"] + 0.3 * run0.details["tox_data"]
    )
    kinds = {x.kind for x in r["recs"]}
    assert {"dedup", "archive_dark", "cache_repeats"} <= kinds
    dedup = next(x for x in r["recs"] if x.kind == "dedup")
    assert (
        dedup.delta_gb < 0 and dedup.delta_rub_year < 0 and dedup.index_after > dedup.index_before
    )


def test_repeat_run_with_same_seed_is_identical(setup: dict[str, int]) -> None:
    _link(setup["trace_id"])
    first, second = _create(setup), _create(setup)
    _execute(first)
    _execute(second)
    assert _result(first)["metrics"] == _result(second)["metrics"]
    assert [x.text for x in _result(first)["recs"]] == [x.text for x in _result(second)["recs"]]


def test_without_inputs_repeat_metric_is_skipped_but_group_b_works(setup: dict[str, int]) -> None:
    experiment_id = _create(setup)
    _execute(experiment_id)
    r = _result(experiment_id)
    assert ("S0", "c_redundant_energy") not in r["metrics"]
    assert ("S0", "d_dark_share") in r["metrics"] and len(r["metrics"]) == 5 * 14
    assert "cache_repeats" not in {x.kind for x in r["recs"]}
