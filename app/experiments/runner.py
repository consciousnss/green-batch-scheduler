"""Ядро эксперимента без БД: прогон стратегий на общем горизонте, метрики, индекс, рекомендации."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from app.scheduling.params import StrategyParams
from app.scheduling.registry import build_scheduler
from app.simulator.engine import simulate
from app.simulator.model import JobSpec, SimConfig
from app.simulator.result import SimResult
from app.toxicity.index import IndexResult, calculate
from app.toxicity.metrics import MetricDef, compute_group_a
from app.toxicity.recommendations import Recommendation, build_recommendations

MAX_POWER_POINTS = 1000

#: callback(шаг, всего шагов, сообщение)
ProgressCallback = Callable[[int, int, str], None]


@dataclass(frozen=True, slots=True)
class StrategyOutcome:
    code: str
    result: SimResult
    metrics: dict[str, float]
    index: IndexResult


@dataclass(frozen=True, slots=True)
class ExperimentOutcome:
    baseline: str
    horizon_s: float
    outcomes: tuple[StrategyOutcome, ...]
    recommendations: tuple[Recommendation, ...]


def run_strategy(
    config: SimConfig, jobs: Sequence[JobSpec], code: str, params: StrategyParams
) -> SimResult:
    return simulate(config, jobs, build_scheduler(code, params))


def common_horizon(first_pass: Mapping[str, SimResult]) -> float:
    """Общий горизонт учёта: самое позднее завершение среди стратегий (ADR-0009)."""
    return max(r.end_time for r in first_pass.values())


def finalize(
    config: SimConfig,
    results: Mapping[str, SimResult],
    definitions: Sequence[MetricDef],
    baseline: str,
) -> ExperimentOutcome:
    """Метрики, индекс и рекомендации по результатам на общем горизонте."""
    metrics = {code: compute_group_a(r, config.tariff) for code, r in results.items()}
    indices = {code: calculate(metrics[code], metrics[baseline], definitions) for code in results}
    horizon = max(r.end_time for r in results.values())
    recommendations = build_recommendations(metrics, indices, horizon, base=baseline)
    outcomes = tuple(StrategyOutcome(c, results[c], metrics[c], indices[c]) for c in results)
    return ExperimentOutcome(baseline, horizon, outcomes, tuple(recommendations))


def run_experiment(
    config: SimConfig,
    jobs: Sequence[JobSpec],
    strategies: Sequence[str],
    params: StrategyParams,
    definitions: Sequence[MetricDef],
    progress: ProgressCallback | None = None,
) -> ExperimentOutcome:
    """Полный прогон: сначала без горизонта, затем пересчёт «коротких» стратегий на общем."""
    codes = list(dict.fromkeys(strategies))
    if not codes:
        raise ValueError("Не выбрано ни одной стратегии.")
    total = 2 * len(codes)
    first: dict[str, SimResult] = {}
    for step, code in enumerate(codes, 1):
        first[code] = run_strategy(replace(config, horizon=None), jobs, code, params)
        if progress:
            progress(step, total, f"{code}: прогон без горизонта")
    horizon = common_horizon(first)
    final: dict[str, SimResult] = {}
    for step, code in enumerate(codes, len(codes) + 1):
        if first[code].end_time < horizon:
            final[code] = run_strategy(replace(config, horizon=horizon), jobs, code, params)
        else:
            final[code] = first[code]
        if progress:
            progress(step, total, f"{code}: учёт на общем горизонте")
    baseline = "S0" if "S0" in final else codes[0]
    return finalize(config, final, definitions, baseline)


def downsample_power(
    series: Sequence[tuple[float, float]], end_time: float, max_points: int = MAX_POWER_POINTS
) -> list[tuple[float, float]]:
    """Ряд мощности → не более `max_points` точек: средняя мощность по равным корзинам.

    Энергия сохраняется: Σ P_корзины · ширина = ∫P dt.
    """
    if not series or end_time <= 0:
        return []
    width = end_time / max_points
    energy = [0.0] * max_points
    for i, (t, power) in enumerate(series):
        t_end = series[i + 1][0] if i + 1 < len(series) else end_time
        lo = min(int(t / width), max_points - 1)
        hi = min(int(t_end / width), max_points - 1)
        for b in range(lo, hi + 1):
            left, right = max(t, b * width), min(t_end, (b + 1) * width)
            if right > left:
                energy[b] += power * (right - left)
    return [(b * width, energy[b] / width) for b in range(max_points)]
