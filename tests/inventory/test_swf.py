import gzip

import pytest

from app.core.errors import ValidationFailed
from app.inventory.swf import SwfTraceSource, assign_deadlines, parse_swf

# поля: 1 job, 2 submit, 3 wait, 4 run, 5 alloc, 6 cpu, 7 mem, 8 req procs, 9 req time,
#       10 req mem, 11 status, 12 user, 13 group, 14 exe, 15 queue, 16 partition, 17 prev, 18 think
SAMPLE = """\
; Version: 2.2
; Comment: тестовая трасса
1 0 5 100 4 -1 -1 4 200 -1 1 7 1 3 1 1 -1 -1
2 10 0 50 -1 -1 -1 8 -1 -1 1 7 1 3 1 1 -1 -1
3 20 0 0 4 -1 -1 4 100 -1 1 7 1 3 1 1 -1 -1
4 30 0 -1 4 -1 -1 4 100 -1 1 7 1 3 1 1 -1 -1
5 40 0 60 -1 -1 -1 -1 100 -1 1 7 1 3 1 1 -1 -1
6 -1 0 60 4 -1 -1 4 100 -1 1 7 1 3 1 1 -1 -1
7 50 0 60 4 -1 -1 4 100 -1 5 7 1 3 1 1 -1 -1
8 60 0 abc 4 -1 -1 4 100 -1 1 7 1 3 1 1 -1 -1
9 70 0 60
10 80 0 30 2 -1 -1 2 90 -1 0 8 1 -1 1 1 -1 -1
"""


def test_parse_report_and_values() -> None:
    parsed = parse_swf(SAMPLE.splitlines())
    assert [j.external_id for j in parsed.jobs] == [1, 2, 10]
    j1, j2, j10 = parsed.jobs
    assert (j1.procs, j1.requested_time_s, j1.runtime_s, j1.submit_ts) == (4, 200, 100, 0)
    assert j2.procs == 8  # allocated = -1 → requested processors
    assert j2.requested_time_s == 50  # запрошенное время неизвестно → фактическое
    assert j1.command_hash and j1.command_hash == parsed.jobs[1].command_hash  # тот же user+exe
    assert j10.command_hash is None  # исполняемый файл неизвестен
    r = parsed.report
    assert r["total_lines"] == 10 and r["jobs"] == 3 and r["requested_time_filled"] == 1
    assert r["dropped"] == {
        "bad_format": 2,
        "bad_runtime": 2,
        "bad_procs": 1,
        "bad_submit": 1,
        "cancelled": 1,
    }
    assert r["dropped_total"] == 7


def test_deadlines_deterministic_and_in_range() -> None:
    def build(seed: int) -> list[tuple[float | None, bool]]:
        jobs = parse_swf(SAMPLE.splitlines()).jobs
        assign_deadlines(jobs, seed, 0.5)
        return [(j.deadline_ts, j.deferrable) for j in jobs]

    assert build(1) == build(1)
    assert build(1) != build(2)
    jobs = parse_swf(SAMPLE.splitlines()).jobs
    assign_deadlines(jobs, 5, 0.5)
    for j in jobs:
        base = max(j.requested_time_s, j.runtime_s)
        assert j.deadline_ts is not None
        assert j.submit_ts + 1.5 * base <= j.deadline_ts <= j.submit_ts + 4 * base


def test_deferrable_share_extremes() -> None:
    jobs = parse_swf(SAMPLE.splitlines()).jobs
    assign_deadlines(jobs, 1, 0.0)
    assert not any(j.deferrable for j in jobs)
    assign_deadlines(jobs, 1, 1.0)
    assert all(j.deferrable for j in jobs)


def test_gzip_and_errors() -> None:
    plain = SwfTraceSource(SAMPLE.encode(), "t.swf")
    zipped = SwfTraceSource(gzip.compress(SAMPLE.encode()), "t.swf.gz")
    assert len(plain.parse().jobs) == len(zipped.parse().jobs) == 3
    assert plain.sha256() != zipped.sha256()
    with pytest.raises(ValidationFailed):
        SwfTraceSource(b"\x1f\x8bnot-gzip").parse()
    with pytest.raises(ValidationFailed) as exc:
        SwfTraceSource(b"; only comments\n").parse()
    assert "не найдено ни одного" in exc.value.message
