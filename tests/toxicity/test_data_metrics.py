import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.toxicity.data_metrics import DataStats, compute_group_b
from app.toxicity.defaults import DEFAULT_GROUP_B, W_COMPUTE, W_DATA
from app.toxicity.index import calculate, combine
from app.toxicity.metrics import MetricDef, compute_group_a
from app.toxicity.recommendations import GB, data_recommendations, repeat_cache_recommendation
from tests.simulator.scenarios import run, tariff
from tests.simulator.test_reference_scenario import A_jobs


def _defs() -> list[MetricDef]:
    return [MetricDef("a", "A", "a", "", 0.0, 1.0, 1.0)]


STATS = DataStats(
    dataset_count=20, total_bytes=1000, duplicate_bytes=100, obsolete_version_bytes=50,
    dark_bytes=200, no_metadata_count=2, anomaly_count=1,
)  # fmt: skip


def test_group_b_shares() -> None:
    v = compute_group_b(STATS)
    assert v == {
        "d_dup_share": 0.1,
        "d_version_share": 0.05,
        "d_dark_share": 0.2,
        "d_nometa_share": 0.1,
        "d_anomaly_share": 0.05,
        "d_overdue_share": 0.0,
        "d_unbacked_share": 0.0,
    }
    assert set(v) == {d.code for d in DEFAULT_GROUP_B}


def test_empty_catalog_gives_zero_shares_and_json_roundtrip() -> None:
    empty = DataStats(0, 0, 0, 0, 0, 0, 0)
    assert set(compute_group_b(empty).values()) == {0.0}
    assert DataStats.from_json(STATS.to_json()) == STATS


def test_combined_index_weights() -> None:
    a = calculate({"a": 0.0}, {}, _defs())
    b = calculate({"a": 1.0}, {}, _defs())
    c = combine(a, b, W_COMPUTE, W_DATA)
    assert c.w_compute == pytest.approx(0.7) and c.w_data == pytest.approx(0.3)
    assert c.toxicity == pytest.approx(0.7 * a.toxicity + 0.3 * b.toxicity)
    assert c.index == pytest.approx(1 - c.toxicity) and c.tox_data == b.toxicity


def test_combined_without_data_equals_compute() -> None:
    a = calculate({"a": 0.0}, {}, _defs())
    c = combine(a, None, 0.7, 0.3)
    assert c.toxicity == a.toxicity and c.tox_data is None and c.w_data == 0.0
    with pytest.raises(ValueError, match="неотрицательны"):
        combine(a, a, 0.0, 0.0)


@given(st.floats(0, 1), st.floats(0, 1), st.floats(0.01, 5), st.floats(0.01, 5))
def test_combined_index_stays_in_unit_interval(x: float, y: float, w1: float, w2: float) -> None:
    a = calculate({"a": x}, {}, _defs())
    b = calculate({"a": y}, {}, _defs())
    c = combine(a, b, w1, w2)
    assert 0 <= c.toxicity <= 1 and abs(c.w_compute + c.w_data - 1) < 1e-9


def test_redundant_energy_metric_counts_only_repeat_jobs() -> None:
    result = run("S0", A_jobs())
    without = compute_group_a(result, tariff())
    assert "c_redundant_energy" not in without
    none_repeat = compute_group_a(result, tariff(), repeat_job_ids=set())
    assert none_repeat["c_redundant_energy"] == 0.0
    both = compute_group_a(result, tariff(), repeat_job_ids={3, 4})
    expected = sum(j.energy_ws for j in result.jobs if j.job_id in (3, 4)) / result.energy_it_ws
    assert both["c_redundant_energy"] == pytest.approx(expected) and 0 < expected < 1


def test_data_recommendations_effects() -> None:
    recs = data_recommendations(
        duplicate_bytes=2 * GB,
        dark_bytes=0,
        cost_month=lambda b: b / GB * 3.0,
        energy_year=lambda b: b / GB * 0.5,
        index_before=0.5,
        index_after_dedup=0.6,
        index_after_archive=0.55,
    )
    (rec,) = recs
    assert rec.kind == "dedup" and rec.delta_gb == pytest.approx(-2.0)
    assert rec.delta_rub_year == pytest.approx(-6.0 * 12) and rec.delta_kwh_year == pytest.approx(
        -1.0
    )
    assert rec.index_after > rec.index_before and "ГБ" in rec.text
    assert data_recommendations(0, 0, lambda b: b, lambda b: b, 0.5, 0.5, 0.5) == []


def test_repeat_cache_recommendation() -> None:
    metrics = {"c_redundant_energy": 0.1, "c_energy": 1000.0, "c_cost": 5000.0, "c_co2": 400.0}
    rec = repeat_cache_recommendation("S3", metrics, factor=2.0, index_before=0.5, index_after=0.55)
    assert rec is not None and rec.kind == "cache_repeats"
    assert rec.delta_kwh_year == pytest.approx(-200.0) and rec.delta_rub_year == pytest.approx(
        -1000.0
    )
    assert (
        repeat_cache_recommendation("S3", {**metrics, "c_redundant_energy": 0.0}, 2.0, 0.5, 0.5)
        is None
    )
    assert repeat_cache_recommendation("S3", {"c_energy": 1.0}, 2.0, 0.5, 0.5) is None


def test_retention_and_backup_shares() -> None:
    stats = DataStats(
        dataset_count=10, total_bytes=1000, duplicate_bytes=0, obsolete_version_bytes=0,
        dark_bytes=0, no_metadata_count=0, anomaly_count=0, overdue_bytes=250, unbacked_bytes=1000,
    )  # fmt: skip
    values = compute_group_b(stats)
    assert values["d_overdue_share"] == 0.25 and values["d_unbacked_share"] == 1.0


def test_old_snapshot_without_new_fields_is_readable() -> None:
    legacy = {
        k: v for k, v in STATS.to_json().items() if k not in ("overdue_bytes", "unbacked_bytes")
    }
    restored = DataStats.from_json(legacy)
    assert restored.overdue_bytes == 0 and restored.unbacked_bytes == 0
