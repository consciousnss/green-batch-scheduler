"""Таблицы результатов эксперимента для CSV и документации: заголовки и строки без БД."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.experiments.sensitivity import SensitivityReport
from app.toxicity.metrics import MetricDef

Row = tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class Table:
    headers: tuple[str, ...]
    rows: list[Row]


def runs_table(runs: Sequence[Any]) -> Table:
    """Итоги по стратегиям; `runs` — прогоны с полями index/toxicity/category/details."""
    return Table(
        (
            "Стратегия",
            "Индекс",
            "Токсичность",
            "Категория",
            "Токсичность вычислений",
            "Токсичность данных",
            "Энергия объекта, кВт·ч",
            "Длительность, ч",
            "Включений узлов",
            "Выключений узлов",
        ),
        [
            (
                r.strategy,
                round(r.index, 4),
                round(r.toxicity, 4),
                r.category,
                round(r.details["tox_compute"], 4),
                None if r.details["tox_data"] is None else round(r.details["tox_data"], 4),
                round(r.details["energy_kwh"], 3),
                round(r.details["makespan_s"] / 3600, 2),
                r.details["boots"],
                r.details["shutdowns"],
            )
            for r in runs
        ],
    )


def metrics_table(
    values: Mapping[str, Mapping[str, float]], definitions: Sequence[MetricDef]
) -> Table:
    codes = list(values)
    rows: list[Row] = [
        (d.code, d.title, d.unit, *(_round(values[c].get(d.code)) for c in codes))
        for d in definitions
        if any(d.code in values[c] for c in codes)
    ]
    return Table(("Метрика", "Название", "Единица", *codes), rows)


def sensitivity_table(report: SensitivityReport) -> Table:
    codes = sorted(report.scenarios[0].indices) if report.scenarios else []
    rows: list[Row] = [
        (
            s.name,
            s.description,
            s.leader,
            round(s.tau, 3),
            " > ".join(s.ranking),
            *(round(s.indices[c], 4) for c in codes),
        )
        for s in report.scenarios
    ]
    return Table(("Сценарий", "Описание", "Лидер", "τ Кендалла", "Ранжирование", *codes), rows)


def monte_carlo_table(report: SensitivityReport) -> Table:
    mc = report.monte_carlo
    return Table(
        ("Стратегия", f"Доля первых мест из {mc.runs}"),
        [(c, round(share, 4)) for c, share in sorted(mc.first_place_share.items())],
    )


def _round(value: float | None) -> float | None:
    return None if value is None else float(f"{value:.6g}")
