from pathlib import Path

from sqlalchemy import func, select

from app.catalog.models import Trace
from app.inventory.import_traces import import_dir
from tests.conftest import run, with_session

SWF = "1 0 0 100 2 -1 -1 2 200 -1 1 4 1 2 1 1 -1 -1\n2 5 0 60 4 -1 -1 4 90 -1 1 4 1 2 1 1 -1 -1\n"


@with_session
async def _count(s):  # type: ignore[no-untyped-def]
    return await s.scalar(select(func.count()).select_from(Trace).where(Trace.name.like("imp-%")))


def test_import_dir_is_idempotent_and_isolates_errors(tmp_path: Path) -> None:
    (tmp_path / "imp-a.swf").write_text(SWF)
    (tmp_path / "imp-bad.swf").write_text("")
    first = run(import_dir(tmp_path))
    assert first["imp-a.swf"].startswith("импортирована") and "2" in first["imp-a.swf"]
    assert first["imp-bad.swf"].startswith("ошибка")
    assert run(import_dir(tmp_path))["imp-a.swf"] == "уже импортирована"
    assert _count() == 1


def test_unpacked_swf_is_skipped_when_archive_exists(tmp_path: Path) -> None:
    import gzip

    from app.inventory.import_traces import list_traces

    (tmp_path / "kth.swf").write_text(SWF)
    (tmp_path / "kth.swf.gz").write_bytes(gzip.compress(SWF.encode()))
    (tmp_path / "other.swf").write_text(SWF)
    assert [p.name for p in list_traces(tmp_path)] == ["kth.swf.gz", "other.swf"]
