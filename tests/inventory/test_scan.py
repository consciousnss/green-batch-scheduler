import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.catalog.models import Dataset, Source
from app.core.clock import FakeClock
from app.core.crypto import get_crypto
from app.inventory import service
from app.inventory.fs import FsSource
from app.inventory.scan import scan_source
from tests.conftest import DATASETS_ROOT, with_session


class FakeProgress:
    def __init__(self) -> None:
        self.events: list[tuple[str, int, int | None, str]] = []

    async def update(self, state: str, done: int, total: int | None, message: str = "") -> None:
        self.events.append((state, done, total, message))


def _tree(name: str) -> Path:
    root = DATASETS_ROOT / name
    shutil.rmtree(root, ignore_errors=True)
    (root / "raw").mkdir(parents=True)
    return root


async def _make_source(s: Any, name: str, rel: str) -> Source:
    source = Source(name=name, kind="fs", params_encrypted=get_crypto().encrypt_json({"path": rel}))
    s.add(source)
    await s.flush()
    return source


async def _datasets(s: Any, source_id: int) -> dict[str, Dataset]:
    rows = await s.scalars(select(Dataset).where(Dataset.source_id == source_id))
    return {d.path: d for d in rows}


@with_session
async def _rescan_scenario(s: Any) -> None:
    root = _tree("scan1")
    (root / "raw" / "a.csv").write_text("aaa")
    (root / "raw" / "b.csv").write_text("bbb")
    (root / "c.txt").write_text("ccc")
    source = await _make_source(s, "scan1", "scan1")
    source_id = source.id
    clock = FakeClock(
        __import__("datetime").datetime(2026, 5, 1, tzinfo=__import__("datetime").UTC)
    )
    progress = FakeProgress()
    connector = service.build_connector(source)

    first = await scan_source(s, source, connector, progress, clock)
    assert first is not None
    assert (first.added, first.updated, first.unchanged, first.missing) == (3, 0, 0, 0)
    assert source.last_scan_status == "ok" and source.last_scan_at == clock.now()
    assert progress.events[-1][0] == "done" and progress.events[-1][1] == 3
    rows = await _datasets(s, source.id)
    assert sorted(rows) == ["c.txt", "raw/a.csv", "raw/b.csv"]
    assert rows["raw/a.csv"].category == "raw" and rows["raw/a.csv"].size_bytes == 3
    assert len(rows["c.txt"].sha256 or "") == 64

    # изменение, удаление, добавление
    (root / "raw" / "a.csv").write_text("changed!")
    (root / "raw" / "b.csv").unlink()
    (root / "d.bin").write_text("new")
    second = await scan_source(s, source, connector, progress, clock)
    assert second is not None
    assert (second.added, second.updated, second.unchanged, second.missing) == (1, 1, 1, 1)
    assert second.hash_changed == 1
    second_msg = source.last_scan_message
    s.expire_all()
    rows = await _datasets(s, source_id)
    assert rows["raw/b.csv"].status == "missing"
    assert rows["raw/a.csv"].size_bytes == 8 and rows["raw/a.csv"].status == "active"
    assert "Изменился хеш" in (second_msg or "")

    # файл вернулся — снова активен, строк не задвоилось
    (root / "raw" / "b.csv").write_text("bbb")
    third = await scan_source(s, source, connector, progress, clock)
    assert third is not None and third.updated == 1 and third.missing == 0
    s.expire_all()
    rows = await _datasets(s, source_id)
    assert len(rows) == 4 and rows["raw/b.csv"].status == "active"


def test_rescan_detects_added_changed_missing() -> None:
    _rescan_scenario()


@with_session
async def _unavailable(s: Any) -> None:
    source = await _make_source(s, "gone", "does-not-exist")
    progress = FakeProgress()
    result = await scan_source(s, source, service.build_connector(source), progress)
    assert result is None
    assert source.last_scan_status == "failed"
    assert "недоступен" in (source.last_scan_message or "")
    assert progress.events[-1][0] == "failed"


def test_unavailable_source_is_reported_not_raised() -> None:
    _unavailable()


@with_session
async def _unexpected(s: Any) -> None:
    class Broken(FsSource):
        def scan(self) -> Any:
            raise RuntimeError("внутренние детали")

    root = _tree("scan2")
    source = await _make_source(s, "scan2", "scan2")
    progress = FakeProgress()
    assert await scan_source(s, source, Broken(root), progress) is None
    assert source.last_scan_status == "failed"
    assert "внутренние детали" not in (source.last_scan_message or "")


def test_unexpected_error_hides_internals() -> None:
    _unexpected()
