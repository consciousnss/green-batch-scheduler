from datetime import UTC, datetime, timedelta

from app.lifecycle.rules import Candidate, Rule, find_expired

NOW = datetime(2026, 10, 25, tzinfo=UTC)
RULES = {
    "logs": Rule(1, "logs", 30, "delete"),
    "telemetry": Rule(2, "telemetry", 90, "archive"),
}


def cand(i: int, category: str | None, days: int | None, created: bool = False) -> Candidate:
    moment = None if days is None else NOW - timedelta(days=days)
    return Candidate(i, category, None if created else moment, moment if created else None)


def test_only_expired_datasets_of_ruled_categories_match() -> None:
    matches = find_expired(
        [cand(1, "logs", 31), cand(2, "logs", 30), cand(3, "telemetry", 100), cand(4, "raw", 999)],
        RULES,
        NOW,
    )
    assert [(m.dataset_id, m.rule.action, m.age_days) for m in matches] == [
        (1, "delete", 31),
        (3, "archive", 100),
    ]


def test_boundary_is_exclusive() -> None:
    assert find_expired([cand(1, "logs", 30)], RULES, NOW) == []


def test_creation_date_is_used_when_modification_is_unknown() -> None:
    assert [
        m.dataset_id for m in find_expired([cand(1, "logs", 40, created=True)], RULES, NOW)
    ] == [1]


def test_no_dates_or_category_means_no_match() -> None:
    assert find_expired([cand(1, "logs", None), cand(2, None, 500)], RULES, NOW) == []
