import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.experiments.runner import downsample_power, run_experiment
from app.scheduling.params import StrategyParams
from app.simulator.workload import generate_poisson_jobs
from app.toxicity.defaults import DEFAULT_GROUP_A
from tests.simulator.scenarios import config

PARAMS = StrategyParams(idle_timeout_s=300, min_on=1)
ALL = ["S0", "S1", "S2", "S3", "S4"]


def _run(seed: int = 7, strategies: list[str] | None = None, progress=None):  # type: ignore[no-untyped-def]
    jobs = generate_poisson_jobs(60, seed=seed, mean_interarrival_s=200, max_procs=8)
    return run_experiment(
        config(nodes=4),
        jobs,
        ALL if strategies is None else strategies,
        PARAMS,
        DEFAULT_GROUP_A,
        progress,
    )


def test_all_strategies_are_compared_on_a_common_horizon() -> None:
    out = _run()
    assert [o.code for o in out.outcomes] == ALL and out.baseline == "S0"
    assert {o.result.end_time for o in out.outcomes} == {out.horizon_s}
    assert all(0 <= o.index.index <= 1 for o in out.outcomes)


def test_same_seed_gives_identical_numbers() -> None:
    a, b = _run(seed=3), _run(seed=3)
    assert a == b
    assert _run(seed=4) != a


def test_baseline_relative_metrics_are_neutral_for_s0() -> None:
    out = _run()
    s0 = out.outcomes[0]
    # у базовой стратегии отношение к себе = 1.0 → токсичность по c_energy = токсичность при x_bad
    assert s0.index.tox_by_metric["c_energy"] == pytest.approx(0.8, abs=1e-3)


def test_baseline_falls_back_to_first_strategy_without_s0() -> None:
    out = _run(strategies=["S2", "S3"])
    assert out.baseline == "S2"


def test_duplicates_collapse_and_empty_is_rejected() -> None:
    assert [o.code for o in _run(strategies=["S1", "S1", "S2"]).outcomes] == ["S1", "S2"]
    with pytest.raises(ValueError, match="стратегии"):
        _run(strategies=[])


def test_progress_reports_every_step() -> None:
    calls: list[tuple[int, int, str]] = []
    _run(strategies=["S0", "S1"], progress=lambda d, t, m: calls.append((d, t, m)))
    assert [c[0] for c in calls] == [1, 2, 3, 4] and {c[1] for c in calls} == {4}


def test_power_saving_strategies_do_not_cost_more_energy_than_s1() -> None:
    out = {o.code: o for o in _run().outcomes}
    assert out["S2"].result.energy_it_ws <= out["S1"].result.energy_it_ws * 1.05


@given(
    st.lists(st.tuples(st.floats(1, 100), st.floats(0, 500)), min_size=1, max_size=30),
    st.integers(1, 50),
)
def test_downsample_conserves_energy(steps: list[tuple[float, float]], buckets: int) -> None:
    t, series = 0.0, []
    for dt, power in steps:
        series.append((t, power))
        t += dt
    exact = sum(
        p * ((series[i + 1][0] if i + 1 < len(series) else t) - tt)
        for i, (tt, p) in enumerate(series)
    )
    points = downsample_power(series, t, buckets)
    width = t / buckets
    assert len(points) == buckets
    assert sum(p * width for _, p in points) == pytest.approx(exact, rel=1e-9, abs=1e-6)


def test_downsample_empty() -> None:
    assert downsample_power([], 100.0) == []
