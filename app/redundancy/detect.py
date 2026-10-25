"""Поиск избыточности над лёгкими записями о датасетах: чистые функции без БД."""

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath

#: суффиксы-«версии»: срезаются с конца имени без расширения
_VERSION_SUFFIX = re.compile(r"[_\-. ]?(v\d+|final|copy|old|backup|bak)$")
_FAR_FUTURE = datetime.max.replace(tzinfo=None)


@dataclass(frozen=True, slots=True)
class DatasetRec:
    id: int
    name: str
    path: str
    size_bytes: int
    sha256: str | None
    created_at: datetime | None
    modified_at: datetime | None
    accessed_at: datetime | None
    has_owner: bool
    category: str | None
    status: str = "active"

    @property
    def active(self) -> bool:
        return self.status == "active"


def _naive(value: datetime | None) -> datetime:
    return value.replace(tzinfo=None) if value else _FAR_FUTURE


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    sha256: str
    size_bytes: int
    keeper: DatasetRec
    copies: tuple[DatasetRec, ...]  # кандидаты на удаление

    @property
    def reclaimable_bytes(self) -> int:
        return self.size_bytes * len(self.copies)

    @property
    def paths(self) -> list[str]:
        return sorted([self.keeper.path, *(c.path for c in self.copies)])


def find_duplicates(records: Iterable[DatasetRec]) -> list[DuplicateGroup]:
    groups: dict[str, list[DatasetRec]] = defaultdict(list)
    for r in records:
        if r.active and r.size_bytes > 0 and r.sha256:
            groups[r.sha256].append(r)
    result = []
    for sha, members in groups.items():
        if len(members) < 2:
            continue
        ordered = sorted(members, key=lambda r: (_naive(r.created_at or r.modified_at), r.path))
        result.append(DuplicateGroup(sha, ordered[0].size_bytes, ordered[0], tuple(ordered[1:])))
    return sorted(result, key=lambda g: (-g.reclaimable_bytes, g.sha256))


def version_core(path: str) -> tuple[str, str, str]:
    """(каталог, расширение, «ядро» имени) для сопоставления версий."""
    p = PurePosixPath(path.lower())
    stem = p.stem
    while True:
        stripped = _VERSION_SUFFIX.sub("", stem)
        if stripped == stem or not stripped:
            break
        stem = stripped
    return str(p.parent), p.suffix, stem


@dataclass(frozen=True, slots=True)
class VersionGroup:
    latest: DatasetRec
    outdated: tuple[DatasetRec, ...]

    @property
    def obsolete_bytes(self) -> int:
        return sum(r.size_bytes for r in self.outdated)

    @property
    def paths(self) -> list[str]:
        return sorted([self.latest.path, *(r.path for r in self.outdated)])


def find_versions(records: Iterable[DatasetRec]) -> list[VersionGroup]:
    groups: dict[tuple[str, str, str], list[DatasetRec]] = defaultdict(list)
    for r in records:
        if r.active and r.sha256:
            groups[version_core(r.path)].append(r)
    result = []
    for members in groups.values():
        if len({m.sha256 for m in members}) < 2:
            continue
        ordered = sorted(
            members, key=lambda r: (_naive(r.modified_at or r.created_at), r.path), reverse=True
        )
        latest = ordered[0]
        outdated = tuple(m for m in ordered[1:] if m.sha256 != latest.sha256)
        result.append(VersionGroup(latest, outdated))
    return sorted(result, key=lambda g: g.latest.path)


@dataclass(frozen=True, slots=True)
class DarkItem:
    record: DatasetRec
    age_days: int


def find_dark(
    records: Iterable[DatasetRec], now: datetime, days: int, used_ids: Collection[int] = ()
) -> list[DarkItem]:
    """Активные датасеты без изменений и обращений ≥ `days` суток и без использующих заданий."""
    current = _naive(now)
    result = []
    for r in records:
        if not r.active or r.id in used_ids:
            continue
        touches = [_naive(t) for t in (r.modified_at, r.accessed_at) if t is not None]
        if not touches:
            continue
        age = (current - max(touches)).days
        if age >= days:
            result.append(DarkItem(r, age))
    return sorted(result, key=lambda d: (-d.age_days, d.record.path))


@dataclass(frozen=True, slots=True)
class Anomalies:
    zero_size: tuple[DatasetRec, ...]
    future_mtime: tuple[DatasetRec, ...]
    no_metadata: tuple[DatasetRec, ...]

    @property
    def total(self) -> int:
        ids = {
            r.id for group in (self.zero_size, self.future_mtime, self.no_metadata) for r in group
        }
        return len(ids)


def find_anomalies(records: Sequence[DatasetRec], now: datetime) -> Anomalies:
    current = _naive(now)
    active = [r for r in records if r.active]
    return Anomalies(
        zero_size=tuple(r for r in active if r.size_bytes == 0),
        future_mtime=tuple(r for r in active if r.modified_at and _naive(r.modified_at) > current),
        no_metadata=tuple(r for r in active if not r.has_owner and not r.category),
    )
