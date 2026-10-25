"""Манифесты копий: чистая логика планирования инкремента и сборки состояния цепочки."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from app.core.errors import BackupIntegrityError

State = Literal["added", "changed", "deleted"]
Kind = Literal["full", "incremental"]

DB_PREFIX = "db/"
FILES_PREFIX = "datasets/"
FORMAT = 1


@dataclass(frozen=True, slots=True)
class FileInfo:
    """Текущее состояние файла или дампа таблицы."""

    size: int
    mtime: float
    sha256: str


@dataclass(frozen=True, slots=True)
class Entry:
    path: str  # `datasets/<путь>` или `db/<схема>.<таблица>.csv`
    state: State
    size: int
    mtime: float
    sha256: str
    #: uid копии, в которой лежит объект; для `deleted` — пусто
    stored_in: str = ""


@dataclass(frozen=True, slots=True)
class Manifest:
    uid: str
    kind: Kind
    parent: str | None
    created_at: str
    alembic_revision: str | None
    entries: tuple[Entry, ...]
    #: число строк каждой таблицы на момент копии (для проверки восстановления БД)
    table_rows: dict[str, int] = field(default_factory=dict)

    def to_bytes(self) -> bytes:
        payload = {
            "format": FORMAT,
            "uid": self.uid,
            "kind": self.kind,
            "parent": self.parent,
            "created_at": self.created_at,
            "alembic_revision": self.alembic_revision,
            "table_rows": self.table_rows,
            "entries": [vars_of(e) for e in self.entries],
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes) -> "Manifest":
        try:
            raw: dict[str, Any] = json.loads(data)
            if raw["format"] != FORMAT:
                raise BackupIntegrityError("Неизвестная версия формата манифеста копии.")
            return cls(
                uid=raw["uid"],
                kind=raw["kind"],
                parent=raw["parent"],
                created_at=raw["created_at"],
                alembic_revision=raw["alembic_revision"],
                table_rows=dict(raw["table_rows"]),
                entries=tuple(Entry(**e) for e in raw["entries"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise BackupIntegrityError(f"Манифест копии повреждён: {exc}") from None


def vars_of(entry: Entry) -> dict[str, Any]:
    return {
        "path": entry.path,
        "state": entry.state,
        "size": entry.size,
        "mtime": entry.mtime,
        "sha256": entry.sha256,
        "stored_in": entry.stored_in,
    }


def plan_backup(
    current: Mapping[str, FileInfo], previous: Mapping[str, Entry] | None, uid: str
) -> list[Entry]:
    """Записи манифеста: всё для полной копии; для инкрементальной — только изменения."""
    entries: list[Entry] = []
    for path in sorted(current):
        info = current[path]
        before = None if previous is None else previous.get(path)
        if before is None:
            state: State = "added"
        elif before.sha256 != info.sha256:
            state = "changed"
        else:
            continue
        entries.append(Entry(path, state, info.size, info.mtime, info.sha256, uid))
    if previous is not None:
        entries.extend(
            Entry(path, "deleted", before.size, before.mtime, before.sha256)
            for path, before in sorted(previous.items())
            if path not in current
        )
    return entries


def resolve_state(chain: Sequence[Manifest]) -> dict[str, Entry]:
    """Состояние на момент последней копии цепочки «полное + инкременты»."""
    if not chain:
        raise BackupIntegrityError("Цепочка копий пуста.")
    if chain[0].kind != "full" or chain[0].parent is not None:
        raise BackupIntegrityError("Цепочка должна начинаться с полной копии.")
    state: dict[str, Entry] = {}
    previous = None
    for manifest in chain:
        if previous is not None and (manifest.kind != "incremental" or manifest.parent != previous):
            raise BackupIntegrityError(
                f"Нарушена цепочка копий: «{manifest.uid}» не следует за «{previous}»."
            )
        for entry in manifest.entries:
            if entry.state == "deleted":
                state.pop(entry.path, None)
            else:
                state[entry.path] = entry
        previous = manifest.uid
    return state


def chain_uids(manifests: Mapping[str, Manifest], uid: str) -> list[str]:
    """Uid копий от полной до `uid` по ссылкам `parent`."""
    result: list[str] = []
    current: str | None = uid
    while current is not None:
        if current in result:
            raise BackupIntegrityError("В цепочке копий обнаружен цикл.")
        manifest = manifests.get(current)
        if manifest is None:
            raise BackupIntegrityError(f"В цепочке не хватает копии «{current}».")
        result.append(current)
        current = manifest.parent
    return result[::-1]
