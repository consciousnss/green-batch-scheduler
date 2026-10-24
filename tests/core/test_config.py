from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BACKUP_TARGET", raising=False)
    s = Settings(_env_file=None)
    assert s.backup_target == "local"
    assert s.backup_dir == Path("data/backups")


def test_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://example:6380/1")
    monkeypatch.setenv("BACKUP_TARGET", "s3")
    s = Settings(_env_file=None)
    assert s.redis_url == "redis://example:6380/1"
    assert s.backup_target == "s3"


def test_invalid_backup_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKUP_TARGET", "ftp")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
