"""Цели хранения копий: локальный каталог или S3-бакет (ADR-0007, ADR-0013)."""

from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from botocore.exceptions import BotoCoreError, ClientError

from app.core.errors import AppError, NotFound


class BackupTarget(Protocol):
    def put(self, key: str, src: Path) -> None: ...
    def get(self, key: str, dst: Path) -> None: ...
    def list(self, prefix: str) -> list[str]: ...
    def delete(self, key: str) -> None: ...


def _check_key(key: str) -> str:
    """Ключ — относительный POSIX-путь без выхода из корня хранилища."""
    path = PurePosixPath(key)
    if not key or path.is_absolute() or ".." in path.parts:
        raise AppError(f"Недопустимый ключ объекта копии: «{key}».")
    return key


class LocalTarget:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / _check_key(key)

    def put(self, key: str, src: Path) -> None:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        with src.open("rb") as fin, tmp.open("wb") as fout:
            while chunk := fin.read(1024 * 1024):
                fout.write(chunk)
        tmp.replace(dst)  # объект появляется целиком или не появляется

    def get(self, key: str, dst: Path) -> None:
        src = self._path(key)
        if not src.is_file():
            raise NotFound(f"Объект копии «{key}» не найден в хранилище.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with src.open("rb") as fin, dst.open("wb") as fout:
            while chunk := fin.read(1024 * 1024):
                fout.write(chunk)

    def list(self, prefix: str) -> list[str]:
        if not self.root.is_dir():
            return []
        keys = (p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())
        return sorted(k for k in keys if k.startswith(prefix) and not k.endswith(".part"))

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3Target:
    def __init__(self, client: Any, bucket: str, prefix: str = "") -> None:
        self._client = client
        self.bucket = bucket
        self.prefix = prefix.strip("/")

    def _key(self, key: str) -> str:
        key = _check_key(key)
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, key: str, src: Path) -> None:
        try:
            self._client.upload_file(str(src), self.bucket, self._key(key))
        except (ClientError, BotoCoreError) as exc:
            raise AppError(f"Не удалось записать копию в S3: {exc}") from None

    def get(self, key: str, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._client.download_file(self.bucket, self._key(key), str(dst))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey"):
                raise NotFound(f"Объект копии «{key}» не найден в хранилище.") from None
            raise AppError(f"Не удалось прочитать копию из S3: {exc}") from None
        except BotoCoreError as exc:
            raise AppError(f"Не удалось прочитать копию из S3: {exc}") from None

    def list(self, prefix: str) -> list[str]:
        strip = len(self.prefix) + 1 if self.prefix else 0
        keys: list[str] = []
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=self._key(prefix)):
                keys.extend(obj["Key"][strip:] for obj in page.get("Contents", []))
        except (ClientError, BotoCoreError) as exc:
            raise AppError(f"Не удалось получить список копий из S3: {exc}") from None
        return sorted(keys)

    def delete(self, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self.bucket, Key=self._key(key))
        except (ClientError, BotoCoreError) as exc:
            raise AppError(f"Не удалось удалить объект копии в S3: {exc}") from None
