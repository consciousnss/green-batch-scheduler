"""Анализ чувствительности ранжирования стратегий к весам метрик (ADR-0014).

Индекс пересчитывается по сохранённым значениям метрик прогонов — повторная симуляция не нужна.
Чистые функции без БД.
"""

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import combinations

from app.toxicity.defaults import W_COMPUTE, W_DATA
from app.toxicity.index import calculate, combine
from app.toxicity.metrics import GROUP_A, GROUP_B, MetricDef

#: доля прогонов Монте-Карло, в которой базовый лидер остаётся первым, чтобы считать его устойчивым
STABLE_SHARE = 0.9
MC_RUNS = 1000
OAT_FACTORS = (0.5, 2.0)
W_COMPUTE_GRID = (0.5, 0.6, 0.7, 0.8, 0.9, 1.0)

#: метрики, на которых «энергетический» профиль делает упор
ENERGY_METRICS = frozenset(
    {"c_energy", "c_idle_share", "c_kwh_per_cpuh", "c_cost", "c_peak_share", "c_co2"}
)
SLA_METRICS = frozenset({"c_deadline_miss", "c_wait"})
PROFILE_FACTOR = 3.0

Values = Mapping[str, Mapping[str, float]]


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    name: str
    description: str
    indices: dict[str, float]
    ranking: tuple[str, ...]
    #: τ Кендалла ранжирования сценария к базовому, [-1; 1]
    tau: float

    @property
    def leader(self) -> str:
        return self.ranking[0]


@dataclass(frozen=True, slots=True)
class MonteCarlo:
    runs: int
    first_place_share: dict[str, float]
    mean_tau: float
    min_tau: float


@dataclass(frozen=True, slots=True)
class SensitivityReport:
    baseline: str
    base_ranking: tuple[str, ...]
    scenarios: tuple[ScenarioResult, ...]
    monte_carlo: MonteCarlo

    @property
    def base_leader(self) -> str:
        return self.base_ranking[0]

    @property
    def leader_changes_in(self) -> tuple[str, ...]:
        return tuple(s.name for s in self.scenarios if s.leader != self.base_leader)

    @property
    def stable(self) -> bool:
        """Лидер не меняется ни в одном сценарии и первый в ≥ 90 % случайных наборов весов."""
        share = self.monte_carlo.first_place_share.get(self.base_leader, 0.0)
        return not self.leader_changes_in and share >= STABLE_SHARE


def evaluate(
    values: Values,
    baseline: str,
    definitions: Sequence[MetricDef],
    w_compute: float = W_COMPUTE,
    w_data: float = W_DATA,
) -> dict[str, float]:
    """Комбинированный индекс каждой стратегии при заданных определениях и весах составляющих."""
    defs_a = [d for d in definitions if d.group == GROUP_A]
    defs_b = [d for d in definitions if d.group == GROUP_B]
    any_values = next(iter(values.values()))
    has_data = bool(defs_b) and all(d.code in any_values for d in defs_b)
    data_index = calculate(any_values, {}, defs_b) if has_data else None
    result: dict[str, float] = {}
    for code, metrics in values.items():
        compute = calculate(metrics, values[baseline], defs_a)
        result[code] = combine(compute, data_index, w_compute, w_data).index
    return result


def ranking(indices: Mapping[str, float]) -> tuple[str, ...]:
    """От лучшей стратегии к худшей; при равенстве — по коду (детерминизм)."""
    return tuple(sorted(indices, key=lambda c: (-indices[c], c)))


def kendall_tau(a: Sequence[str], b: Sequence[str]) -> float:
    """τ Кендалла двух ранжирований одного набора без совпадений."""
    if set(a) != set(b):
        raise ValueError("Ранжирования должны содержать одни и те же стратегии.")
    if len(a) < 2:
        return 1.0
    position = {code: i for i, code in enumerate(b)}
    pairs = list(combinations(a, 2))
    concordant = sum(1 for x, y in pairs if position[x] < position[y])
    return (2 * concordant - len(pairs)) / len(pairs)


def _weighted(
    definitions: Sequence[MetricDef], factors: Mapping[str, float], reset: bool = False
) -> list[MetricDef]:
    """Веса = базовый вес × множитель; при `reset` базовый вес принимается равным 1."""
    return [
        replace(d, weight=(1.0 if reset else d.weight) * factors.get(d.code, 1.0))
        for d in definitions
    ]


def run_sensitivity(
    values: Values,
    baseline: str,
    definitions: Sequence[MetricDef],
    w_compute: float = W_COMPUTE,
    w_data: float = W_DATA,
    seed: int = 42,
    runs: int = MC_RUNS,
) -> SensitivityReport:
    """Базовое ранжирование (веса из определений), детерминированные сценарии и Монте-Карло."""
    if baseline not in values:
        raise ValueError("Базовая стратегия отсутствует среди прогонов.")
    base = ranking(evaluate(values, baseline, definitions, w_compute, w_data))
    codes = [d.code for d in definitions if any(d.code in m for m in values.values())]

    def scenario(
        name: str, description: str, defs: Sequence[MetricDef], wc: float, wd: float
    ) -> ScenarioResult:
        indices = evaluate(values, baseline, defs, wc, wd)
        order = ranking(indices)
        return ScenarioResult(name, description, indices, order, kendall_tau(order, base))

    results = [
        scenario(
            "equal", "Все метрики с равным весом", _weighted(definitions, {}), w_compute, w_data
        )
    ]
    for factor in OAT_FACTORS:
        for code in codes:
            results.append(
                scenario(
                    f"{code} ×{factor:g}",
                    f"Вес метрики {code} умножен на {factor:g}, остальные равны",
                    _weighted(definitions, {code: factor}),
                    w_compute,
                    w_data,
                )
            )
    for name, description, group in (
        ("energy", "Упор на энергию, стоимость и выбросы (вес ×3)", ENERGY_METRICS),
        ("sla", "Упор на сроки и ожидание (вес ×3)", SLA_METRICS),
    ):
        factors = {code: PROFILE_FACTOR for code in group}
        results.append(
            scenario(name, description, _weighted(definitions, factors), w_compute, w_data)
        )
    stored = _weighted(definitions, {})
    for wc in W_COMPUTE_GRID:
        results.append(
            scenario(
                f"W_выч={wc:g}",
                f"Вес вычислений {wc:g}, данных {1 - wc:.1f}",
                stored,
                wc,
                1 - wc,
            )
        )
    return SensitivityReport(
        baseline,
        base,
        tuple(results),
        _monte_carlo(values, baseline, definitions, base, seed, runs),
    )


def _monte_carlo(
    values: Values,
    baseline: str,
    definitions: Sequence[MetricDef],
    base: tuple[str, ...],
    seed: int,
    runs: int,
) -> MonteCarlo:
    rng = random.Random(seed)
    wins = dict.fromkeys(values, 0)
    taus: list[float] = []
    for _ in range(runs):
        draws = [rng.gammavariate(1.0, 1.0) for _ in definitions]  # Дирихле(1, …, 1)
        factors = {d.code: g * len(definitions) for d, g in zip(definitions, draws, strict=True)}
        wc = rng.uniform(0.5, 1.0)
        order = ranking(
            evaluate(values, baseline, _weighted(definitions, factors, True), wc, 1 - wc)
        )
        wins[order[0]] += 1
        taus.append(kendall_tau(order, base))
    n = max(runs, 1)
    return MonteCarlo(
        runs=runs,
        first_place_share={c: w / n for c, w in wins.items()},
        mean_tau=sum(taus) / len(taus) if taus else 1.0,
        min_tau=min(taus) if taus else 1.0,
    )
