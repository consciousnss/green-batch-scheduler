"""Метрики токсичности вычислений (группа A, docs/metrics.md) из результата симуляции."""

from collections.abc import Collection
from dataclasses import dataclass

from app.simulator.result import SimResult
from app.simulator.tariff import TariffModel

GROUP_A = "A"
GROUP_B = "B"
HOUR_S = 3600.0


@dataclass(frozen=True, slots=True)
class MetricDef:
    """Определение метрики: опорные значения шкалы Харрингтона, вес и его источник.

    `relative_to_baseline`: x_good/x_bad заданы как отношение к значению базовой стратегии
    эксперимента (ADR-0010), иначе — абсолютные.
    """

    code: str
    group: str
    title: str
    unit: str
    x_good: float
    x_bad: float
    weight: float
    relative_to_baseline: bool = False
    weight_source: str = ""


def compute_group_a(
    result: SimResult, tariff: TariffModel, repeat_job_ids: Collection[int] | None = None
) -> dict[str, float]:
    """Значения метрик группы A.

    `c_redundant_energy` считается, только если известны повторы (`repeat_job_ids` не None):
    энергия заданий-повторов / энергия ИТ. Без данных о входах метрика пропускается.
    """
    total_ws = result.energy_it_ws
    core_hours = sum(j.procs * (j.end - j.start) for j in result.jobs) / HOUR_S
    max_price = max(z.rub_per_kwh for z in tariff.zones)
    peak_names = {z.name for z in tariff.zones if z.rub_per_kwh == max_price}
    peak_ws = sum(ws for name, ws in result.energy_by_zone_ws.items() if name in peak_names)
    values = {
        "c_energy": result.energy_kwh,
        "c_idle_share": result.idle_share,
        "c_util": result.utilisation,
        "c_kwh_per_cpuh": result.energy_kwh / core_hours if core_hours else 0.0,
        "c_cost": result.cost_rub,
        "c_peak_share": peak_ws / total_ws if total_ws else 0.0,
        "c_co2": result.co2_kg,
        "c_deadline_miss": result.deadline_miss_share,
        "c_wait": result.mean_wait_s / HOUR_S,
    }
    if repeat_job_ids is not None:
        repeat_ws = sum(j.energy_ws for j in result.jobs if j.job_id in repeat_job_ids)
        values["c_redundant_energy"] = repeat_ws / total_ws if total_ws else 0.0
    return values
