"""Интегральный индекс экологичности вычислений: свёртка желательностей Харрингтона весами."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.toxicity.harrington import Scale, category
from app.toxicity.metrics import MetricDef


@dataclass(frozen=True, slots=True)
class IndexResult:
    #: токсичность каждой учтённой метрики, [0; 1]
    tox_by_metric: dict[str, float]
    #: фактически применённые веса (нормированы на сумму 1)
    weights: dict[str, float]
    #: токсичность составляющей «вычисления» = Σ w_i · tox_i
    toxicity: float
    #: индекс экологичности I = 1 − tox
    index: float
    category: str
    #: метрики, для которых нет значения и которые исключены из свёртки
    skipped: tuple[str, ...]


def metric_x(definition: MetricDef, value: float, baseline: float | None) -> float | None:
    """Значение на шкале метрики: абсолютное или отношение к базовой стратегии (ADR-0010)."""
    if not definition.relative_to_baseline:
        return value
    if baseline is None or baseline <= 0:
        return None
    return value / baseline


def calculate(
    values: Mapping[str, float],
    baseline: Mapping[str, float],
    definitions: Sequence[MetricDef],
) -> IndexResult:
    """Индекс одной стратегии. Метрики без значения исключаются, веса остальных нормируются."""
    tox: dict[str, float] = {}
    raw_weights: dict[str, float] = {}
    skipped: list[str] = []
    for d in definitions:
        x = metric_x(d, values[d.code], baseline.get(d.code)) if d.code in values else None
        if x is None or d.weight <= 0:
            skipped.append(d.code)
            continue
        tox[d.code] = Scale(d.x_good, d.x_bad).toxicity(x)
        raw_weights[d.code] = d.weight
    total = sum(raw_weights.values())
    if total <= 0:
        raise ValueError("Нет ни одной метрики с положительным весом.")
    weights = {code: w / total for code, w in raw_weights.items()}
    toxicity = sum(weights[code] * tox[code] for code in tox)
    return IndexResult(tox, weights, toxicity, 1.0 - toxicity, category(toxicity), tuple(skipped))
