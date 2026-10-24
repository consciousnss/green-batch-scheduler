import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.core.crypto import Crypto
from app.core.errors import AppError, SourceUnavailable
from app.inventory.fs import FsSource
from app.inventory.s3 import S3Source


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_fs_scan_collects_metadata(tmp_path: Path) -> None:
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "a.CSV").write_bytes(b"hello")
    (tmp_path / "top.txt").write_bytes(b"")
    (tmp_path / "noext").write_bytes(b"x")
    outside = tmp_path.parent / "outside-secret.txt"
    outside.write_text("secret")
    (tmp_path / "link.txt").symlink_to(outside)  # ссылки не разыменовываются

    source = FsSource(tmp_path)
    assert source.count() == 3
    metas = {m.path: m for m in source.scan()}
    assert sorted(metas) == ["noext", "raw/a.CSV", "top.txt"]
    a = metas["raw/a.CSV"]
    assert (a.name, a.type, a.size, a.category) == ("a.CSV", "csv", 5, "raw")
    assert a.sha256 == _sha(b"hello")
    assert metas["top.txt"].sha256 == _sha(b"") and metas["top.txt"].category is None
    assert metas["noext"].type is None
    assert a.mtime is not None and a.atime is not None and a.owner


def test_fs_scan_order_is_deterministic(tmp_path: Path) -> None:
    for name in ("b", "a", "c"):
        (tmp_path / name).write_text(name)
    assert [m.path for m in FsSource(tmp_path).scan()] == ["a", "b", "c"]


def test_fs_unreadable_file_has_no_hash(tmp_path: Path) -> None:
    f = tmp_path / "locked"
    f.write_text("x")
    f.chmod(0)
    if os.access(f, os.R_OK):
        pytest.skip("процесс читает файлы без прав (root)")
    assert next(iter(FsSource(tmp_path).scan())).sha256 is None


def test_fs_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(SourceUnavailable) as exc:
        FsSource(tmp_path / "nope").test_connection()
    assert "недоступен" in exc.value.message
    with pytest.raises(SourceUnavailable):
        list(FsSource(tmp_path / "nope").scan())


class _Body:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def iter_chunks(self, size: int) -> Any:
        for i in range(0, len(self._data), size):
            yield self._data[i : i + size]


class FakeS3:
    def __init__(self, objects: dict[str, bytes], fail: bool = False) -> None:
        self.objects, self.fail = objects, fail

    def head_bucket(self, Bucket: str) -> None:  # noqa: N803
        if self.fail:
            raise ClientError({"Error": {"Code": "404", "Message": "no bucket"}}, "HeadBucket")

    def get_paginator(self, _name: str) -> "FakeS3":
        return self

    def paginate(self, Bucket: str, Prefix: str) -> Any:  # noqa: N803
        from datetime import UTC, datetime

        yield {
            "Contents": [
                {"Key": k, "Size": len(v), "LastModified": datetime(2026, 1, 1, tzinfo=UTC)}
                for k, v in sorted(self.objects.items())
                if k.startswith(Prefix)
            ]
        }

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        return {"Body": _Body(self.objects[Key])}


def test_s3_scan() -> None:
    client = FakeS3({"data/raw/a.parquet": b"abc", "data/dir/": b"", "other/x.csv": b"zz"})
    metas = list(S3Source(client, "bucket", "data/").scan())
    assert [m.path for m in metas] == ["data/raw/a.parquet"]
    m = metas[0]
    assert (m.type, m.size, m.category, m.atime, m.owner) == ("parquet", 3, "raw", None, None)
    assert m.sha256 == _sha(b"abc")


def test_s3_unavailable() -> None:
    with pytest.raises(SourceUnavailable):
        S3Source(FakeS3({}, fail=True), "bucket").test_connection()


def test_crypto_roundtrip_and_errors() -> None:
    from cryptography.fernet import Fernet

    crypto = Crypto(Fernet.generate_key().decode())
    token = crypto.encrypt_json({"secret_key": "s3cr3t", "имя": "значение"})
    assert "s3cr3t" not in token
    assert crypto.decrypt_json(token) == {"secret_key": "s3cr3t", "имя": "значение"}
    other = Crypto(Fernet.generate_key().decode())
    with pytest.raises(AppError):
        other.decrypt_json(token)
    with pytest.raises(AppError):
        Crypto("")
    with pytest.raises(AppError):
        Crypto("not-a-key")
