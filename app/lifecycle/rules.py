"""Оценка правил retention: чистая функция над лёгкими записями."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class Rule:
    id: int
    category: str
    keep_days: int
    action: str  # archive | delete


@dataclass(frozen=True, slots=True)
class Candidate:
    id: int
    category: str | None
    modified_at: datetime | None
    created_at: datetime | None


@dataclass(frozen=True, slots=True)
class Match:
    dataset_id: int
    rule: Rule
    age_days: int


def find_expired(
    candidates: Iterable[Candidate], rules: Mapping[str, Rule], now: datetime
) -> list[Match]:
    """Датасеты, чей возраст (по дате изменения, иначе создания) превысил срок правила категории.

    Датасеты без категории и без дат не подпадают ни под одно правило.
    """
    result: list[Match] = []
    for item in candidates:
        rule = rules.get(item.category or "")
        moment = item.modified_at or item.created_at
        if rule is None or moment is None:
            continue
        if now - moment > timedelta(days=rule.keep_days):
            result.append(Match(item.id, rule, (now - moment).days))
    return sorted(result, key=lambda m: m.dataset_id)
