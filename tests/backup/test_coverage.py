"""Метрика d_unbacked_share: какая часть объёма не покрыта последней копией (ADR-0014)."""

import base64
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from app.backup import service
from app.backup.targets import LocalTarget
from app.core.clock import FakeClock
from app.core.config import Settings, get_settings
from app.lifecycle import service as lifecycle
from tests.conftest import DATASETS_ROOT, with_session
from tests.lifecycle.test_service import NOW, _rule, ids  # noqa: F401  (фикстура)

CLOCK = FakeClock(NOW)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return get_settings().model_copy(
        update={
            "backup_key": base64.b64encode(os.urandom(32)).decode(),
            "backup_dir": tmp_path / "backups",
            "datasets_dir": DATASETS_ROOT,
        }
    )


@with_session
async def _unbacked(s: Any, settings: Settings) -> int:
    return await service.unbacked_bytes(s, settings)


@with_session
async def _backup(s: Any, kind: str, settings: Settings) -> None:
    CLOCK.advance(timedelta(hours=1))
    target = LocalTarget(settings.backup_dir)
    await service.run_backup(s, kind, clock=CLOCK, target=target, settings=settings)


def total(_ids: dict[str, int]) -> int:
    return sum(p.stat().st_size for p in (DATASETS_ROOT / "lc").rglob("*") if p.is_file())


def test_without_backups_everything_is_unbacked(ids: dict[str, int], settings: Settings) -> None:  # noqa: F811
    assert _unbacked(settings) == total(ids) > 0


def test_after_full_backup_nothing_is_unbacked(ids: dict[str, int], settings: Settings) -> None:  # noqa: F811
    _backup("full", settings)
    assert _unbacked(settings) == 0


def test_changed_file_hash_mismatch_is_unbacked(ids: dict[str, int], settings: Settings) -> None:  # noqa: F811
    _backup("full", settings)

    @with_session
    async def change_hash(s: Any) -> None:
        from app.catalog.models import Dataset

        dataset = await s.get(Dataset, ids["logs/new.log"])
        dataset.sha256 = "0" * 64  # в каталоге новый хеш, в копии — старый
        await s.commit()

    change_hash()
    size = len("new")
    assert _unbacked(settings) == size


def test_incremental_chain_counts_as_covered(ids: dict[str, int], settings: Settings) -> None:  # noqa: F811
    _backup("full", settings)
    (DATASETS_ROOT / "lc" / "raw" / "x.csv").write_text("changed")
    _backup("incremental", settings)
    # каталог не пересканирован: хеш в каталоге старый, в цепочке — новый
    assert _unbacked(settings) == len("x")  # учитывается размер из каталога


@with_session
async def _overdue(s: Any) -> int:
    return await lifecycle.overdue_bytes(s, NOW)


def test_overdue_bytes_follow_retention_rules(ids: dict[str, int]) -> None:  # noqa: F811
    assert _overdue() == 0  # правил нет
    _rule("logs", "30", "delete")
    assert _overdue() == len("old")  # old.log старше 30 дней, new.log — свежий


def test_missing_fernet_key_means_unknown_coverage_not_a_crash(
    ids: dict[str, int],  # noqa: F811
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _backup("full", settings)
    from app.backup import service as backup_service
    from app.core.errors import AppError

    def no_key() -> Any:
        raise AppError("Не задан FERNET_KEY")

    monkeypatch.setattr(backup_service, "get_crypto", no_key)
    assert _unbacked(settings) == total(ids)
