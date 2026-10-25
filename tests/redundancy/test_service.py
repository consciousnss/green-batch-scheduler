"""Приёмка M5: всё, что заложил генератор демо-данных, находится по `demo_manifest`."""

import shutil
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select

from app.auth.models import Role
from app.catalog.models import Job, Source, Trace
from app.core.clock import FakeClock
from app.core.errors import NotFound, ValidationFailed
from app.inventory import service as inventory
from app.inventory.demo_data import generate_datasets
from app.inventory.scan import scan_source
from app.redundancy import service
from app.redundancy.models import DuplicateDecision
from tests.conftest import DATASETS_ROOT, with_session
from tests.inventory.test_scan import FakeProgress, _make_source

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
CLOCK = FakeClock(NOW)


@with_session
async def _prepare(s: Any) -> dict[str, Any]:
    root = DATASETS_ROOT / "m5demo"
    shutil.rmtree(root, ignore_errors=True)
    manifest = generate_datasets(root, seed=42, now=NOW)
    source = await _make_source(s, "m5demo", "m5demo")
    await scan_source(s, source, inventory.build_connector(source), FakeProgress(), CLOCK)
    return manifest


@with_session
async def _rescan(s: Any) -> None:
    source = await s.scalar(select(Source).where(Source.name == "m5demo"))
    await scan_source(s, source, inventory.build_connector(source), FakeProgress(), CLOCK)


@pytest.fixture
def manifest() -> dict[str, Any]:
    return _prepare()


@with_session
async def _report(s: Any) -> service.Report:
    return await service.build_report(s, CLOCK, dark_days=365)


def test_everything_planted_is_found(manifest: dict[str, Any]) -> None:
    report = _report()
    assert {tuple(g.paths) for g in report.duplicates} == {
        tuple(sorted(g)) for g in manifest["duplicate_groups"]
    }
    assert {tuple(g.paths) for g in report.versions} == {
        tuple(sorted(g)) for g in manifest["version_groups"]
    }
    assert {d.record.path for d in report.dark} == set(manifest["dark_files"])
    assert {r.path for r in report.anomalies.zero_size} == set(manifest["anomalies"]["zero_size"])
    assert {r.path for r in report.anomalies.future_mtime} == set(
        manifest["anomalies"]["future_mtime"]
    )
    assert report.anomalies.no_metadata == ()


def test_reclaimable_volume_and_shares(manifest: dict[str, Any]) -> None:
    report = _report()
    expected = sum(g.size_bytes * len(g.copies) for g in report.duplicates)
    assert report.duplicate_bytes == expected > 0
    assert 0 < report.redundant_bytes <= report.total_bytes
    assert report.redundant_bytes >= report.dark_bytes
    stats = report.data_stats()
    assert stats.anomaly_count == 2 and stats.dataset_count == report.dataset_count


@with_session
async def _decide(s: Any, sha: str, status: str) -> str:
    user = await make_user_row(s)
    decision = await service.decide_duplicates(s, sha, status, user, CLOCK)
    return str(decision.status)


async def make_user_row(s: Any) -> Any:
    from app.auth import service as auth

    return await auth.create_user(s, "planner-x", "password-123", Role.PLANNER)


@with_session
async def _decision(s: Any, sha: str) -> str | None:
    d = await s.get(DuplicateDecision, sha)
    return None if d is None else str(d.status)


def test_decision_is_keyed_by_hash_and_survives_rescan(manifest: dict[str, Any]) -> None:
    sha = _report().duplicates[0].sha256
    assert _decide(sha, "confirmed") == "confirmed"
    _rescan()  # повторное сканирование не стирает решение
    assert _decision(sha) == "confirmed"
    report = _report()
    assert report.decisions[sha] == "confirmed" and report.confirmed_bytes > 0


def test_decision_for_unknown_group_or_status(manifest: dict[str, Any]) -> None:
    with pytest.raises(NotFound):
        _decide("0" * 64, "confirmed")
    with pytest.raises(ValidationFailed):
        _decide(_report().duplicates[0].sha256, "maybe")


@with_session
async def _make_trace_and_link(s: Any, share: float) -> tuple[int, service.Report]:
    trace = Trace(name="m5-trace", sha256="f" * 64, jobs_count=40)
    s.add(trace)
    await s.flush()
    s.add_all(
        Job(
            trace_id=trace.id, external_id=i, submit_ts=i * 10.0, runtime_s=100.0, procs=2,
            requested_time_s=200.0, command_hash=f"cmd{i % 3}",
        )
        for i in range(40)
    )  # fmt: skip
    await s.flush()
    linked = await service.link_inputs(s, trace.id, seed=3, repeat_share=share, clock=CLOCK)
    return linked, await service.build_report(s, CLOCK, dark_days=365)


def test_linked_inputs_produce_repeats_and_make_files_not_dark(manifest: dict[str, Any]) -> None:
    linked, report = _make_trace_and_link(1.0)
    assert linked == 40
    assert report.repeats.jobs_with_inputs == 40
    # все задания одной команды читают одни входы: повторов 40 − 3 оригинала
    assert report.repeats.repeat_jobs == 37 and report.repeats.repeat_share == pytest.approx(
        37 / 40
    )
    assert report.repeats.repeat_core_hours == pytest.approx(37 * 2 * 100 / 3600)
    assert report.repeats.top_commands[0][1] >= 12


def test_link_inputs_validation() -> None:
    with pytest.raises(ValidationFailed, match="Доля"):
        _make_trace_and_link(1.5)
    with pytest.raises(ValidationFailed, match="нет датасетов"):
        _make_trace_and_link(0.5)  # каталог пуст


def test_compress_ratio_helper() -> None:
    assert service.compress_ratio([b"a" * 10_000]) < 0.05  # type: ignore[operator]
    assert service.compress_ratio([]) is None
    import os

    assert service.compress_ratio([os.urandom(10_000)]) > 0.95  # type: ignore[operator]


@with_session
async def _link_and_dark(s: Any) -> tuple[set[str], set[str]]:
    trace = Trace(name="m5-trace2", sha256="e" * 64, jobs_count=60)
    s.add(trace)
    await s.flush()
    s.add_all(
        Job(
            trace_id=trace.id, external_id=i, submit_ts=float(i), runtime_s=10.0, procs=1,
            requested_time_s=20.0, command_hash=f"c{i % 5}",
        )
        for i in range(60)
    )  # fmt: skip
    await s.flush()
    before = {d.record.path for d in (await service.build_report(s, CLOCK, 365)).dark}
    await service.link_inputs(s, trace.id, seed=1, repeat_share=0.5, clock=CLOCK)
    after = {d.record.path for d in (await service.build_report(s, CLOCK, 365)).dark}
    return before, after


def test_synthetic_inputs_never_use_dark_files(manifest: dict[str, Any]) -> None:
    before, after = _link_and_dark()
    assert before == after == set(manifest["dark_files"])


@with_session
async def _no_command_trace(s: Any) -> tuple[frozenset[int] | None, int]:
    trace = Trace(name="m5-nocmd", sha256="d" * 64, jobs_count=10)
    s.add(trace)
    await s.flush()
    s.add_all(
        Job(
            trace_id=trace.id, external_id=i, submit_ts=float(i), runtime_s=10.0, procs=1,
            requested_time_s=20.0, command_hash=None,
        )
        for i in range(10)
    )  # fmt: skip
    await s.flush()
    await service.link_inputs(s, trace.id, seed=1, repeat_share=1.0, clock=CLOCK)
    report = await service.build_report(s, CLOCK, 365)
    return await service.trace_repeat_ids(s, trace.id), report.repeats.jobs_without_command


def test_jobs_without_command_hash_are_never_repeats(manifest: dict[str, Any]) -> None:
    repeat_ids, without = _no_command_trace()
    assert repeat_ids is None  # метрика неизвестна, а не «ноль повторов»
    assert without == 10
