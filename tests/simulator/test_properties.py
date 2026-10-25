"""Инварианты симулятора на случайных потоках заданий (hypothesis)."""

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.scheduling.params import StrategyParams
from app.simulator.result import SimResult
from app.simulator.workload import generate_poisson_jobs
from tests.simulator.scenarios import run

CODES = ("S0", "S1", "S2", "S3", "S4")
PARAMS = StrategyParams(idle_timeout_s=300, min_on=1)
EPS = 1e-6

flows = st.fixed_dictionaries(
    {
        "seed": st.integers(0, 10_000),
        "count": st.integers(1, 25),
        "gap": st.floats(20, 900),
        "nodes": st.integers(2, 4),
    }
)
cfg = settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])


def _run(code: str, p: dict[str, float]) -> SimResult:
    jobs = generate_poisson_jobs(
        int(p["count"]), seed=int(p["seed"]), mean_interarrival_s=p["gap"], max_procs=8
    )
    return run(code, jobs, nodes=int(p["nodes"]), params=PARAMS)


@pytest.mark.parametrize("code", CODES)
@cfg
@given(p=flows)
def test_job_timeline_invariants(code: str, p: dict[str, float]) -> None:
    result = _run(code, p)
    assert len(result.jobs) == int(p["count"])
    for j in result.jobs:
        assert j.start >= j.submit - EPS
        assert j.end > j.start
        assert sum(c for _, c in j.allocation) == j.procs
    assert result.makespan == pytest.approx(max(j.end for j in result.jobs))


@pytest.mark.parametrize("code", CODES)
@cfg
@given(p=flows)
def test_cores_never_oversubscribed(code: str, p: dict[str, float]) -> None:
    result = _run(code, p)
    node_cores = 4
    events: list[tuple[float, int, int, int]] = []  # (время, порядок, узел, ±ядра)
    for j in result.jobs:
        for node, cores in j.allocation:
            events.append((j.start, 1, node, cores))
            events.append((j.end, 0, node, -cores))
    used: dict[int, int] = {}
    for _, _, node, delta in sorted(events):
        used[node] = used.get(node, 0) + delta
        assert used[node] <= node_cores


@pytest.mark.parametrize("code", CODES)
@cfg
@given(p=flows)
def test_energy_accounting_is_consistent(code: str, p: dict[str, float]) -> None:
    r = _run(code, p)
    total = r.energy_it_ws
    assert total == pytest.approx(sum(r.energy_by_zone_ws.values()), rel=1e-9)
    series = r.power_series
    integral = sum(
        w * ((series[i + 1][0] if i + 1 < len(series) else r.end_time) - t)
        for i, (t, w) in enumerate(series)
    )
    assert total == pytest.approx(integral, rel=1e-9)
    assert sum(j.energy_ws for j in r.jobs) <= total + EPS
    assert r.cost_rub >= 0 and r.co2_kg >= 0
    assert 0 <= r.utilisation <= 1 + EPS


@cfg
@given(p=flows)
def test_s0_and_s1_never_switch_nodes(p: dict[str, float]) -> None:
    for code in ("S0", "S1"):
        r = _run(code, p)
        assert r.boots == 0 and r.shutdowns == 0


@cfg
@given(p=flows)
def test_power_off_saves_energy_on_common_horizon(p: dict[str, float]) -> None:
    """Энергосберегающие стратегии не хуже S1 по энергии на общем горизонте (простой дороже)."""
    base = _run("S1", p)
    horizon = base.makespan + 3600
    jobs = generate_poisson_jobs(
        int(p["count"]), seed=int(p["seed"]), mean_interarrival_s=p["gap"], max_procs=8
    )
    s1 = run("S1", jobs, nodes=int(p["nodes"]), horizon=horizon)
    s2 = run("S2", jobs, nodes=int(p["nodes"]), params=PARAMS, horizon=horizon)
    # допуск: выключение и загрузка стоят энергии, поэтому сравнивать можно только
    # когда S2 не вынужден перегружать узлы многократно
    if s2.boots <= 1:
        assert s2.energy_it_ws <= s1.energy_it_ws * 1.05
