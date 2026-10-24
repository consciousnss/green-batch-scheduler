import hashlib
import os
import pwd
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from app.core.errors import SourceUnavailable
from app.inventory.base import ObjectMeta

CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _owner(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _ts(value: float) -> datetime:
    return datetime.fromtimestamp(value, UTC)


class FsSource:
    kind = "fs"

    def __init__(self, root: Path) -> None:
        self.root = root

    def test_connection(self) -> None:
        if not self.root.is_dir():
            raise SourceUnavailable(f"Каталог «{self.root}» недоступен или не существует.")
        if not os.access(self.root, os.R_OK | os.X_OK):
            raise SourceUnavailable(f"Нет прав на чтение каталога «{self.root}».")

    def _files(self) -> Iterator[Path]:
        # Детерминированный порядок; символические ссылки не разыменовываем
        # (иначе ссылка могла бы вывести сканирование за пределы корня)
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames.sort()
            for filename in sorted(filenames):
                path = Path(dirpath) / filename
                if not path.is_symlink():
                    yield path

    def count(self) -> int | None:
        return sum(1 for _ in self._files())

    def scan(self) -> Iterator[ObjectMeta]:
        self.test_connection()
        for path in self._files():
            rel = path.relative_to(self.root)
            try:
                st = path.stat()
            except OSError:
                continue  # файл исчез во время обхода
            try:
                digest: str | None = sha256_file(path)
            except OSError:
                digest = None
            yield ObjectMeta(
                path=rel.as_posix(),
                name=path.name,
                type=path.suffix.lstrip(".").lower() or None,
                size=st.st_size,
                owner=_owner(st.st_uid),
                ctime=_ts(st.st_ctime),
                mtime=_ts(st.st_mtime),
                atime=_ts(st.st_atime),
                sha256=digest,
                category=rel.parts[0] if len(rel.parts) > 1 else None,
            )
