import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.toxicity.defaults import DEFAULT_GROUP_A
from app.toxicity.index import calculate
from app.toxicity.metrics import MetricDef
from app.toxicity.recommendations import SLA_TOLERANCE, YEAR_S, build_recommendations

GOOD = {
    "c_energy": 80.0, "c_idle_share": 0.05, "c_util": 0.8, "c_kwh_per_cpuh": 0.8,
    "c_cost": 80.0, "c_peak_share": 0.3, "c_co2": 40.0, "c_deadline_miss": 0.02, "c_wait": 0.5,
}  # fmt: skip
BASE = {**GOOD, "c_energy": 100.0, "c_kwh_per_cpuh": 1.0, "c_cost": 100.0, "c_co2": 50.0}


def two(
    x_good: float = 0.0, x_bad: float = 1.0, w1: float = 1.0, w2: float = 1.0
) -> list[MetricDef]:
    return [
        MetricDef("a", "A", "a", "", x_good, x_bad, w1),
        MetricDef("b", "A", "b", "", x_good, x_bad, w2),
    ]


def test_reference_values_give_toxicity_02_and_index_08() -> None:
    r = calculate({"a": 0.0, "b": 0.0}, {}, two())
    assert r.toxicity == pytest.approx(0.2, abs=1e-3) and r.index == pytest.approx(0.8, abs=1e-3)
    assert r.category == "хорошо"


def test_weights_are_normalised_and_applied() -> None:
    r = calculate({"a": 0.0, "b": 1.0}, {}, two(w1=3.0, w2=1.0))
    assert r.weights == {"a": 0.75, "b": 0.25}
    assert r.toxicity == pytest.approx(0.75 * 0.2 + 0.25 * 0.8, abs=2e-3)


def test_missing_metric_is_skipped_and_weights_renormalised() -> None:
    r = calculate({"a": 0.0}, {}, two())
    assert r.skipped == ("b",) and r.weights == {"a": 1.0}


def test_relative_metric_uses_baseline() -> None:
    defs = [MetricDef("e", "A", "e", "", 0.8, 1.0, 1.0, relative_to_baseline=True)]
    same = calculate({"e": 500.0}, {"e": 500.0}, defs)  # x = 1.0 → «плохо» опорное
    better = calculate({"e": 400.0}, {"e": 500.0}, defs)  # x = 0.8 → «хорошо» опорное
    assert same.toxicity == pytest.approx(0.8, abs=1e-3)
    assert better.toxicity == pytest.approx(0.2, abs=1e-3)


def test_relative_metric_without_baseline_is_skipped() -> None:
    defs = [
        MetricDef("e", "A", "e", "", 0.8, 1.0, 1.0, relative_to_baseline=True),
        MetricDef("a", "A", "a", "", 0.0, 1.0, 1.0),
    ]
    assert calculate({"e": 1.0, "a": 0.0}, {}, defs).skipped == ("e",)


def test_no_weighted_metrics_is_an_error() -> None:
    with pytest.raises(ValueError, match="положительным весом"):
        calculate({}, {}, two())
    with pytest.raises(ValueError):
        calculate({"a": 0.0}, {}, two(w1=0.0))


def test_default_definitions_are_marked_as_placeholders() -> None:
    assert len({d.code for d in DEFAULT_GROUP_A}) == len(DEFAULT_GROUP_A) == 10
    assert all("ЗАГЛУШКА" in d.weight_source and d.x_good != d.x_bad for d in DEFAULT_GROUP_A)


@given(st.lists(st.floats(-5, 5), min_size=2, max_size=2), st.floats(0.1, 10), st.floats(0.1, 10))
def test_index_is_complement_of_toxicity(xs: list[float], w1: float, w2: float) -> None:
    r = calculate({"a": xs[0], "b": xs[1]}, {}, two(w1=w1, w2=w2))
    assert 0 <= r.toxicity <= 1 and r.index == pytest.approx(1 - r.toxicity)
    assert sum(r.weights.values()) == pytest.approx(1.0)


def test_recommendations_effect_and_year_factor() -> None:
    metrics = {"S0": BASE, "S2": GOOD}
    idx = {c: calculate(m, BASE, DEFAULT_GROUP_A) for c, m in metrics.items()}
    span = YEAR_S / 10  # прогон = 1/10 года → factor 10
    recs = build_recommendations(metrics, idx, span)
    assert [r.kind for r in recs] == ["best_index"] and recs[0].to_code == "S2"
    r = recs[0]
    assert r.delta_kwh_year == pytest.approx(-200.0) and r.delta_rub_year == pytest.approx(-200.0)
    assert r.delta_co2_year == pytest.approx(-100.0) and r.index_after > r.index_before
    assert r.inputs["factor"] == pytest.approx(10.0) and "S2" in r.text


def test_recommendations_skip_strategies_breaking_deadlines() -> None:
    bad = {**GOOD, "c_deadline_miss": BASE["c_deadline_miss"] + SLA_TOLERANCE + 0.01}
    metrics = {"S0": BASE, "S4": bad}
    idx = {c: calculate(m, BASE, DEFAULT_GROUP_A) for c, m in metrics.items()}
    assert build_recommendations(metrics, idx, 1000.0) == []


def test_recommendations_distinguish_energy_and_cost_winners() -> None:
    low_energy = {**GOOD, "c_energy": 60.0, "c_cost": 95.0}
    low_cost = {**GOOD, "c_energy": 85.0, "c_cost": 60.0}
    metrics = {"S0": BASE, "S2": low_energy, "S4": low_cost}
    idx = {c: calculate(m, BASE, DEFAULT_GROUP_A) for c, m in metrics.items()}
    recs = build_recommendations(metrics, idx, 1000.0)
    texts = {r.to_code: r.text for r in recs}
    assert "энергии" in texts["S2"] and "стоимости" in texts["S4"]
    assert len(recs) == len(texts) == 2
    assert build_recommendations(metrics, idx, 0.0) == []
