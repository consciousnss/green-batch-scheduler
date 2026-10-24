"""Интерфейс источников данных и описание найденного объекта."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class ObjectMeta:
    path: str  # путь/ключ относительно корня источника
    name: str
    type: str | None  # расширение без точки
    size: int
    owner: str | None
    ctime: datetime | None
    mtime: datetime | None
    atime: datetime | None
    sha256: str | None  # None — объект не удалось прочитать
    category: str | None = None


class SourceConnector(Protocol):
    kind: str

    def test_connection(self) -> None:
        """Бросает SourceUnavailable, если источник недоступен."""
        ...

    def count(self) -> int | None:
        """Число объектов для прогресса (None — неизвестно)."""
        ...

    def scan(self) -> Iterator[ObjectMeta]: ...
