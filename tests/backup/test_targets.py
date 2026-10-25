from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.backup.targets import BackupTarget, LocalTarget, S3Target
from app.core.errors import AppError, NotFound


class FakeS3:
    """Минимальная замена boto3-клиента: словарь ключ → байты."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def upload_file(self, filename: str, bucket: str, key: str) -> None:
        self.objects[key] = Path(filename).read_bytes()

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        if key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        Path(filename).write_bytes(self.objects[key])

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop(Key, None)

    def get_paginator(self, name: str) -> Any:
        outer = self

        class Paginator:
            def paginate(self, Bucket: str, Prefix: str) -> list[dict[str, Any]]:  # noqa: N803
                return [{"Contents": [{"Key": k} for k in outer.objects if k.startswith(Prefix)]}]

        return Paginator()


@pytest.fixture(params=["local", "s3"])
def target(request: pytest.FixtureRequest, tmp_path: Path) -> BackupTarget:
    if request.param == "local":
        return LocalTarget(tmp_path / "store")
    return S3Target(FakeS3(), "backups", prefix="gbs")


def test_put_get_list_delete(target: BackupTarget, tmp_path: Path) -> None:
    src = tmp_path / "src.bin"
    src.write_bytes(b"payload")
    target.put("b1/data/a.enc", src)
    target.put("b1/manifest.enc", src)
    target.put("b2/manifest.enc", src)
    assert target.list("b1/") == ["b1/data/a.enc", "b1/manifest.enc"]
    out = tmp_path / "out" / "a"
    target.get("b1/data/a.enc", out)
    assert out.read_bytes() == b"payload"
    target.delete("b1/data/a.enc")
    assert target.list("b1/") == ["b1/manifest.enc"]


def test_missing_object_is_not_found(target: BackupTarget, tmp_path: Path) -> None:
    with pytest.raises(NotFound):
        target.get("nope", tmp_path / "x")


@pytest.mark.parametrize("key", ["../escape", "/abs", "a/../../b", ""])
def test_keys_cannot_escape_root(target: BackupTarget, tmp_path: Path, key: str) -> None:
    src = tmp_path / "s"
    src.write_bytes(b"x")
    with pytest.raises(AppError):
        target.put(key, src)


def test_empty_local_target_lists_nothing(tmp_path: Path) -> None:
    assert LocalTarget(tmp_path / "absent").list("") == []
