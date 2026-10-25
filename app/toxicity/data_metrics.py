"""Метрики токсичности данных кластера (группа B, docs/metrics.md) по снимку состояния данных."""

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class DataStats:
    """Снимок состояния данных; хранится в эксперименте (воспроизводимость индекса)."""

    dataset_count: int
    total_bytes: int
    duplicate_bytes: int  # копии полных дубликатов
    obsolete_version_bytes: int  # устаревшие версии
    dark_bytes: int
    no_metadata_count: int
    anomaly_count: int
    #: объём активных датасетов старше срока retention своей категории (ADR-0014)
    overdue_bytes: int = 0
    #: объём активных датасетов вне последней завершённой цепочки копий (ADR-0014)
    unbacked_bytes: int = 0

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "DataStats":
        return cls(**data)


def compute_group_b(stats: DataStats) -> dict[str, float]:
    total = stats.total_bytes
    count = stats.dataset_count

    def share(part: int, whole: int) -> float:
        return part / whole if whole else 0.0

    return {
        "d_dup_share": share(stats.duplicate_bytes, total),
        "d_version_share": share(stats.obsolete_version_bytes, total),
        "d_dark_share": share(stats.dark_bytes, total),
        "d_nometa_share": share(stats.no_metadata_count, count),
        "d_anomaly_share": share(stats.anomaly_count, count),
        "d_overdue_share": share(stats.overdue_bytes, total),
        "d_unbacked_share": share(stats.unbacked_bytes, total),
    }
