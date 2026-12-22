import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.experiments.sensitivity import (
    evaluate,
    kendall_tau,
    ranking,
    run_sensitivity,
)
from app.toxicity.metrics import GROUP_A, MetricDef


def defs(*codes: str, weight: float = 1.0) -> list[MetricDef]:
    return [MetricDef(c, GROUP_A, c, "", 0.0, 1.0, weight) for c in codes]


# S1 лучше по a, S2 лучше по b; S0 — базовая, худшая по обеим
VALUES = {
    "S0": {"a": 0.9, "b": 0.9},
    "S1": {"a": 0.1, "b": 0.6},
    "S2": {"a": 0.5, "b": 0.1},
}


def test_dominating_weight_selects_best_for_that_metric() -> None:
    heavy_a = [*defs("a", weight=100.0), *defs("b", weight=1.0)]
    heavy_b = [*defs("a", weight=1.0), *defs("b", weight=100.0)]
    assert ranking(evaluate(VALUES, "S0", heavy_a))[0] == "S1"
    assert ranking(evaluate(VALUES, "S0", heavy_b))[0] == "S2"


@given(st.floats(0.01, 50))
def test_scaling_all_weights_keeps_ranking(factor: float) -> None:
    base = ranking(evaluate(VALUES, "S0", defs("a", "b")))
    scaled = ranking(evaluate(VALUES, "S0", defs("a", "b", weight=factor)))
    assert scaled == base


def test_kendall_tau() -> None:
    assert kendall_tau(["x", "y", "z"], ["x", "y", "z"]) == 1.0
    assert kendall_tau(["x", "y", "z"], ["z", "y", "x"]) == -1.0
    assert kendall_tau(["x"], ["x"]) == 1.0
    assert kendall_tau(["x", "y", "z"], ["x", "z", "y"]) == pytest.approx(1 / 3)
    with pytest.raises(ValueError, match="одни и те же"):
        kendall_tau(["x"], ["y"])


def test_ties_are_broken_by_code() -> None:
    assert ranking({"S2": 0.5, "S1": 0.5, "S0": 0.1}) == ("S1", "S2", "S0")


def test_report_is_deterministic_and_shares_sum_to_one() -> None:
    a = run_sensitivity(VALUES, "S0", defs("a", "b"), seed=7, runs=200)
    b = run_sensitivity(VALUES, "S0", defs("a", "b"), seed=7, runs=200)
    assert a == b
    assert sum(a.monte_carlo.first_place_share.values()) == pytest.approx(1.0)
    assert -1 <= a.monte_carlo.min_tau <= a.monte_carlo.mean_tau <= 1


def test_close_race_is_reported_as_unstable() -> None:
    report = run_sensitivity(VALUES, "S0", defs("a", "b"), runs=300)
    assert not report.stable  # лидер зависит от весов
    assert report.leader_changes_in


def test_dominant_strategy_is_stable() -> None:
    values = {
        "S0": {"a": 0.9, "b": 0.9},
        "S1": {"a": 0.1, "b": 0.1},
        "S2": {"a": 0.5, "b": 0.5},
    }
    report = run_sensitivity(values, "S0", defs("a", "b"), runs=300)
    assert report.stable and report.base_leader == "S1"
    assert report.monte_carlo.min_tau == 1.0


def test_single_strategy_does_not_break() -> None:
    report = run_sensitivity({"S0": {"a": 0.5}}, "S0", defs("a"), runs=10)
    assert report.base_ranking == ("S0",) and report.stable


def test_unknown_baseline_is_rejected() -> None:
    with pytest.raises(ValueError, match="Базовая"):
        run_sensitivity(VALUES, "S9", defs("a", "b"))


def test_scenarios_cover_oat_profiles_and_grid() -> None:
    names = {s.name for s in run_sensitivity(VALUES, "S0", defs("a", "b"), runs=5).scenarios}
    assert {"equal", "a ×0.5", "b ×2", "energy", "sla", "W_выч=0.7"} <= names
