"""Рекомендации «перейти на стратегию X» с прогнозом эффекта (docs/metrics.md)."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from app.toxicity.index import IndexResult

YEAR_S = 365 * 24 * 3600.0
#: допустимое ухудшение доли сорванных дедлайнов, чтобы стратегию рекомендовать
SLA_TOLERANCE = 0.05


@dataclass(frozen=True, slots=True)
class Recommendation:
    kind: str  # best_index | min_energy | min_cost
    from_code: str
    to_code: str
    text: str
    delta_kwh_year: float
    delta_rub_year: float
    delta_co2_year: float
    delta_deadline_miss: float
    delta_wait_h: float
    index_before: float
    index_after: float
    #: исходные числа, по которым посчитан эффект (воспроизводимость)
    inputs: dict[str, float] = field(default_factory=dict)


def _build(
    kind: str,
    label: str,
    base: str,
    target: str,
    metrics: Mapping[str, Mapping[str, float]],
    indices: Mapping[str, IndexResult],
    factor: float,
) -> Recommendation:
    a, b = metrics[base], metrics[target]
    d_kwh = (b["c_energy"] - a["c_energy"]) * factor
    d_rub = (b["c_cost"] - a["c_cost"]) * factor
    d_co2 = (b["c_co2"] - a["c_co2"]) * factor
    d_miss = b["c_deadline_miss"] - a["c_deadline_miss"]
    d_wait = b["c_wait"] - a["c_wait"]
    text = (
        f"{label}: перейти с {base} на {target}. Прогноз за год: "
        f"{d_kwh:+,.0f} кВт·ч, {d_rub:+,.0f} руб, {d_co2:+,.0f} кг CO₂; "
        f"доля сорванных дедлайнов {d_miss:+.1%}, среднее ожидание {d_wait:+.2f} ч; "
        f"индекс {indices[base].index:.3f} → {indices[target].index:.3f}."
    )
    inputs = {
        "factor": factor,
        "base_energy_kwh": a["c_energy"],
        "target_energy_kwh": b["c_energy"],
        "base_cost_rub": a["c_cost"],
        "target_cost_rub": b["c_cost"],
        "base_co2_kg": a["c_co2"],
        "target_co2_kg": b["c_co2"],
    }
    return Recommendation(
        kind, base, target, text, d_kwh, d_rub, d_co2, d_miss, d_wait,
        indices[base].index, indices[target].index, inputs,
    )  # fmt: skip


def build_recommendations(
    metrics: Mapping[str, Mapping[str, float]],
    indices: Mapping[str, IndexResult],
    span_s: float,
    base: str = "S0",
) -> list[Recommendation]:
    """Лучший переход от `base` по индексу, по энергии и по стоимости.

    Рекомендуются только стратегии, не ухудшающие долю сорванных дедлайнов больше чем на
    `SLA_TOLERANCE`; одна и та же цель не повторяется.
    """
    if base not in metrics or span_s <= 0:
        return []
    factor = YEAR_S / span_s
    allowed = [
        code
        for code in metrics
        if code != base
        and metrics[code]["c_deadline_miss"] <= metrics[base]["c_deadline_miss"] + SLA_TOLERANCE
    ]
    picks: list[tuple[str, str, str]] = []
    if allowed:
        picks.append(
            ("best_index", "Наибольший индекс", max(allowed, key=lambda c: indices[c].index))
        )
        picks.append(
            ("min_energy", "Минимум энергии", min(allowed, key=lambda c: metrics[c]["c_energy"]))
        )
        picks.append(
            ("min_cost", "Минимум стоимости", min(allowed, key=lambda c: metrics[c]["c_cost"]))
        )
    # одна цель, выигравшая по нескольким критериям, — одна рекомендация с общим заголовком
    grouped: dict[str, list[tuple[str, str]]] = {}
    for kind, label, target in picks:
        grouped.setdefault(target, []).append((kind, label))
    result: list[Recommendation] = []
    for target, reasons in grouped.items():
        if indices[target].index <= indices[base].index and all(
            k == "best_index" for k, _ in reasons
        ):
            continue
        kinds = [
            k
            for k, _ in reasons
            if k != "best_index" or indices[target].index > indices[base].index
        ]
        label = " и ".join(lbl for k, lbl in reasons if k in kinds).lower().capitalize()
        result.append(_build(kinds[0], label, base, target, metrics, indices, factor))
    return result
