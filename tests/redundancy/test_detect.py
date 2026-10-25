from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.redundancy.detect import (
    DatasetRec,
    find_anomalies,
    find_dark,
    find_duplicates,
    find_versions,
    version_core,
)

NOW = datetime(2026, 10, 25, tzinfo=UTC)


def rec(
    i: int,
    path: str,
    sha: str | None = "a",
    size: int = 100,
    age: int = 10,
    status: str = "active",
    owner: bool = True,
    category: str | None = "x",
    accessed_age: int | None = None,
) -> DatasetRec:
    modified = NOW - timedelta(days=age)
    accessed = None if accessed_age is None else NOW - timedelta(days=accessed_age)
    return DatasetRec(
        i,
        path.rsplit("/", 1)[-1],
        path,
        size,
        sha,
        modified,
        modified,
        accessed,
        owner,
        category,
        status,
    )


def test_duplicates_group_by_hash_and_keep_the_oldest() -> None:
    records = [
        rec(1, "raw/a.csv", "h1", age=5),
        rec(2, "copy/a.csv", "h1", age=90),
        rec(3, "old/a.csv", "h1", age=60),
        rec(4, "raw/b.csv", "h2"),
    ]
    (group,) = find_duplicates(records)
    assert group.keeper.path == "copy/a.csv"
    assert {c.path for c in group.copies} == {"old/a.csv", "raw/a.csv"}
    assert group.reclaimable_bytes == 200


def test_duplicates_ignore_empty_missing_unhashed_and_inactive() -> None:
    records = [
        rec(1, "a", "h", size=0),
        rec(2, "b", "h", size=0),
        rec(3, "c", None),
        rec(4, "d", None),
        rec(5, "e", "x", status="missing"),
        rec(6, "f", "x"),
    ]
    assert find_duplicates(records) == []


@pytest.mark.parametrize(
    ("path", "core"),
    [
        ("models/forecast_v1.pkl", ("models", ".pkl", "forecast")),
        ("results/report_final.csv", ("results", ".csv", "report")),
        ("results/report_final_v2.csv", ("results", ".csv", "report")),
        ("Raw/Sensors_2026_01.CSV", ("raw", ".csv", "sensors_2026_01")),
        ("x/data_copy.csv", ("x", ".csv", "data")),
        ("v1.txt", ("", ".txt", "v1")),
    ],
)
def test_version_core(path: str, core: tuple[str, str, str]) -> None:
    got = version_core(path)
    assert got[1:] == core[1:] and got[0] in (core[0], ".")


def test_versions_need_same_dir_extension_and_different_content() -> None:
    records = [
        rec(1, "models/forecast_v1.pkl", "a", age=40),
        rec(2, "models/forecast_v2.pkl", "b", age=20),
        rec(3, "models/forecast_v3.pkl", "c", age=0),
        rec(4, "results/report_final.csv", "d", age=90),
        rec(5, "results/report_final_v2.csv", "e", age=45),
        rec(6, "raw/sensors_2026_01.csv", "f"),
        rec(7, "raw/sensors_2026_02.csv", "g"),
        rec(8, "other/forecast_v1.pkl", "z"),
    ]
    groups = find_versions(records)
    assert [g.paths for g in groups] == [
        ["models/forecast_v1.pkl", "models/forecast_v2.pkl", "models/forecast_v3.pkl"],
        ["results/report_final.csv", "results/report_final_v2.csv"],
    ]
    assert groups[0].latest.path == "models/forecast_v3.pkl" and len(groups[0].outdated) == 2


def test_same_content_is_not_a_version() -> None:
    records = [rec(1, "a/x_v1.bin", "same"), rec(2, "a/x_v2.bin", "same")]
    assert find_versions(records) == []


def test_dark_data_threshold_usage_and_missing_dates() -> None:
    records = [
        rec(1, "old.bin", age=800),
        rec(2, "borderline.bin", age=365),
        rec(3, "young.bin", age=364),
        rec(4, "used.bin", age=900),
        rec(5, "read_recently.bin", age=900, accessed_age=3),
        DatasetRec(6, "n", "nodates.bin", 1, "z", None, None, None, True, "x"),
    ]
    dark = find_dark(records, NOW, 365, used_ids={4})
    assert [d.record.path for d in dark] == ["old.bin", "borderline.bin"]
    assert dark[1].age_days == 365


def test_anomalies() -> None:
    records = [
        rec(1, "zero", size=0),
        rec(2, "future", age=-30),
        rec(3, "nometa", owner=False, category=None),
        rec(4, "ok"),
        rec(5, "gone", size=0, status="missing"),
    ]
    a = find_anomalies(records, NOW)
    assert [r.path for r in a.zero_size] == ["zero"]
    assert [r.path for r in a.future_mtime] == ["future"]
    assert [r.path for r in a.no_metadata] == ["nometa"]
    assert a.total == 3


@given(st.lists(st.tuples(st.sampled_from("abcd"), st.integers(1, 10_000)), max_size=40))
def test_reclaimable_never_exceeds_total_and_keeper_is_kept(items: list[tuple[str, int]]) -> None:
    sizes: dict[str, int] = {}
    records = []
    for i, (sha, size) in enumerate(items):
        size = sizes.setdefault(sha, size)  # одинаковое содержимое — одинаковый размер
        records.append(rec(i, f"d/f{i}.bin", sha, size=size, age=i))
    groups = find_duplicates(records)
    total = sum(r.size_bytes for r in records)
    assert sum(g.reclaimable_bytes for g in groups) <= total
    for g in groups:
        assert g.keeper not in g.copies and len(g.copies) >= 1
