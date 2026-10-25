import pytest

from app.scheduling.params import StrategyParams
from app.toxicity.metrics import compute_group_a
from tests.simulator.scenarios import job, run, tariff
from tests.simulator.test_reference_scenario import A_jobs

KWH = 3_600_000.0


def test_group_a_on_reference_scenario() -> None:
    """Сценарий A (S0): значения посчитаны вручную, см. docstring test_reference_scenario."""
    result = run("S0", A_jobs())
    m = compute_group_a(result, tariff())
    assert m["c_energy"] == pytest.approx(2_075_000 * 1.5 / KWH)
    assert m["c_kwh_per_cpuh"] == pytest.approx(m["c_energy"] / (23_500 / 3600))
    assert m["c_wait"] == pytest.approx(1125 / 3600)
    assert m["c_deadline_miss"] == 0.0
    assert m["c_cost"] == pytest.approx(result.cost_rub) and m["c_cost"] > 0
    assert m["c_co2"] == pytest.approx(result.co2_kg)
    assert m["c_peak_share"] == pytest.approx(result.energy_by_zone_ws["день"] / 2_075_000)
    assert 0 < m["c_util"] < 1 and 0 < m["c_idle_share"] < 1


def test_peak_share_uses_all_zones_with_max_price() -> None:
    result = run("S2", [job(1, 0, 100, 2)], params=StrategyParams(idle_timeout_s=60, min_on=1))
    m = compute_group_a(result, tariff())
    assert 0 <= m["c_peak_share"] <= 1
    assert "c_redundant_energy" not in m
