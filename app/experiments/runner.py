"""Ядро эксперимента без БД: прогон стратегий на общем горизонте, метрики, индекс, рекомендации."""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace

from app.costs.model import StorageRates
from app.scheduling.params import StrategyParams
from app.scheduling.registry import build_scheduler
from app.simulator.engine import simulate
from app.simulator.model import JobSpec, SimConfig
from app.simulator.result import SimResult
from app.toxicity.data_metrics import DataStats, compute_group_b
from app.toxicity.defaults import W_COMPUTE, W_DATA
from app.toxicity.index import CombinedIndex, IndexResult, calculate, combine
from app.toxicity.metrics import GROUP_A, GROUP_B, MetricDef, compute_group_a
from app.toxicity.recommendations import (
    YEAR_S,
    Recommendation,
    build_recommendations,
    data_recommendations,
    repeat_cache_recommendation,
)

MAX_POWER_POINTS = 1000

#: callback(шаг, всего шагов, сообщение)
ProgressCallback = Callable[[int, int, str], None]


@dataclass(frozen=True, slots=True)
class DataContext:
    """Состояние данных на момент запуска (группа B) и удельные показатели хранения."""

    stats: DataStats
    rates: StorageRates | None = None


@dataclass(frozen=True, slots=True)
class StrategyOutcome:
    code: str
    result: SimResult
    metrics: dict[str, float]  # группа A и (одинаковая для всех стратегий) группа B
    index: IndexResult  # токсичность вычислений
    combined: CombinedIndex


@dataclass(frozen=True, slots=True)
class ExperimentOutcome:
    baseline: str
    horizon_s: float
    outcomes: tuple[StrategyOutcome, ...]
    recommendations: tuple[Recommendation, ...]
    data_index: IndexResult | None = None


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
    data: DataContext | None = None,
    repeat_ids: Collection[int] | None = None,
    w_compute: float = W_COMPUTE,
    w_data: float = W_DATA,
) -> ExperimentOutcome:
    """Метрики, индексы и рекомендации по результатам на общем горизонте."""
    defs_a = [d for d in definitions if d.group == GROUP_A]
    defs_b = [d for d in definitions if d.group == GROUP_B]
    metrics_a = {code: compute_group_a(r, config.tariff, repeat_ids) for code, r in results.items()}
    data_values = compute_group_b(data.stats) if data and data.stats.dataset_count else None
    data_index = calculate(data_values, {}, defs_b) if data_values and defs_b else None
    compute = {c: calculate(metrics_a[c], metrics_a[baseline], defs_a) for c in results}
    combined = {c: combine(compute[c], data_index, w_compute, w_data) for c in results}
    horizon = max(r.end_time for r in results.values())
    recommendations = build_recommendations(metrics_a, combined, horizon, base=baseline)
    best = max(results, key=lambda c: combined[c].index)
    extra: list[Recommendation] = []
    if "c_redundant_energy" in metrics_a[best]:
        no_repeats = {**metrics_a[best], "c_redundant_energy": 0.0}
        after = combine(
            calculate(no_repeats, metrics_a[baseline], defs_a), data_index, w_compute, w_data
        )
        cache = repeat_cache_recommendation(
            best, metrics_a[best], YEAR_S / horizon, combined[best].index, after.index
        )
        if cache:
            extra.append(cache)
    if data and data.rates and data_values and defs_b:
        stats = data.stats

        def index_without(**changes: int) -> float:
            values = compute_group_b(replace(stats, **changes))
            return combine(compute[best], calculate(values, {}, defs_b), w_compute, w_data).index

        extra.extend(
            data_recommendations(
                stats.duplicate_bytes,
                stats.dark_bytes,
                data.rates.monthly_cost_rub,
                data.rates.annual_energy_kwh,
                combined[best].index,
                index_without(duplicate_bytes=0),
                index_without(dark_bytes=0),
            )
        )
    outcomes = tuple(
        StrategyOutcome(
            c, results[c], {**metrics_a[c], **(data_values or {})}, compute[c], combined[c]
        )
        for c in results
    )
    return ExperimentOutcome(
        baseline, horizon, outcomes, tuple(recommendations + extra), data_index
    )


def run_experiment(
    config: SimConfig,
    jobs: Sequence[JobSpec],
    strategies: Sequence[str],
    params: StrategyParams,
    definitions: Sequence[MetricDef],
    progress: ProgressCallback | None = None,
    data: DataContext | None = None,
    repeat_ids: Collection[int] | None = None,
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
    return finalize(config, final, definitions, baseline, data, repeat_ids)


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
