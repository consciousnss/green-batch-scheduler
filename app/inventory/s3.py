import hashlib
import posixpath
from collections.abc import Iterator
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.core.errors import SourceUnavailable
from app.inventory.base import ObjectMeta

CHUNK = 1024 * 1024


class S3Source:
    """Бакет S3 (SeaweedFS и др.). SHA-256 считается потоково: ETag в S3 — это MD5, не SHA-256."""

    kind = "s3"

    def __init__(self, client: Any, bucket: str, prefix: str = "") -> None:
        self._client = client
        self.bucket = bucket
        self.prefix = prefix

    def test_connection(self) -> None:
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except (ClientError, BotoCoreError) as exc:
            raise SourceUnavailable(f"Бакет «{self.bucket}» недоступен: {exc}") from None

    def _objects(self) -> Iterator[dict[str, Any]]:
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=self.prefix):
                for obj in page.get("Contents", []):
                    if not obj["Key"].endswith("/"):
                        yield obj
        except (ClientError, BotoCoreError) as exc:
            raise SourceUnavailable(f"Не удалось получить список объектов: {exc}") from None

    def count(self) -> int | None:
        return None

    def _sha256(self, key: str) -> str | None:
        try:
            body = self._client.get_object(Bucket=self.bucket, Key=key)["Body"]
            digest = hashlib.sha256()
            for chunk in body.iter_chunks(CHUNK):
                digest.update(chunk)
            return digest.hexdigest()
        except (ClientError, BotoCoreError):
            return None

    def scan(self) -> Iterator[ObjectMeta]:
        self.test_connection()
        for obj in self._objects():
            key = obj["Key"]
            name = posixpath.basename(key)
            parts = key.removeprefix(self.prefix).strip("/").split("/")
            yield ObjectMeta(
                path=key,
                name=name,
                type=posixpath.splitext(name)[1].lstrip(".").lower() or None,
                size=int(obj["Size"]),
                owner=None,
                ctime=None,
                mtime=obj.get("LastModified"),
                atime=None,  # S3 не хранит время обращения
                sha256=self._sha256(key),
                category=parts[0] if len(parts) > 1 else None,
            )
