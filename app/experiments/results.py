"""Выгрузка результатов эксперимента для главы 2 ПЗ: CSV, SVG и раздел docs/results.md.

Запуск: `python -m app.experiments.results <id эксперимента>` (`make results ID=<id>`).
Раздел документа между маркерами пересоздаётся при каждом запуске; текст вне маркеров не трогается.
"""

import argparse
import asyncio
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.db import session_scope
from app.experiments import exports, service, svgchart
from app.experiments.models import Experiment
from app.experiments.sensitivity import SensitivityReport
from app.reports.export import to_csv

OUT_DIR = Path("docs/results")
DOC = Path("docs/results.md")
STATE_TITLES = {
    "busy": "работа",
    "idle": "простой",
    "boot": "загрузка/выключение",
    "off": "выключен",
}


@dataclass(frozen=True, slots=True)
class ResultsData:
    experiment_id: int
    title: str
    params: Mapping[str, str]
    runs: exports.Table
    metrics: exports.Table
    sensitivity: SensitivityReport | None
    recommendations: Sequence[str]
    energy_by_state_kwh: Mapping[str, Mapping[str, float]]
    index: Mapping[str, float]


def marker(experiment_id: int, edge: str) -> str:
    return f"<!-- results:{edge} exp={experiment_id} -->"


def md_table(table: exports.Table) -> str:
    def cell(value: Any) -> str:
        return "—" if value is None else str(value).replace("|", "\\|")

    lines = [
        "| " + " | ".join(table.headers) + " |",
        "|" + "|".join("---" for _ in table.headers) + "|",
    ]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in table.rows]
    return "\n".join(lines)


def render_section(data: ResultsData) -> str:
    """Раздел результатов в Markdown (таблицы и ссылки на файлы)."""
    prefix = f"results/exp{data.experiment_id}"
    parts = [
        marker(data.experiment_id, "begin"),
        f"### Эксперимент № {data.experiment_id}: {data.title}",
        "",
        "Параметры:",
        "",
        *[f"- {name}: {value}" for name, value in data.params.items()],
        "",
        "#### Итоги по стратегиям",
        "",
        md_table(data.runs),
        "",
        f"![Индекс экологичности]({prefix}-index.svg)",
        "",
        f"![Энергия по состояниям узлов]({prefix}-energy-states.svg)",
        "",
        "#### Значения метрик",
        "",
        md_table(data.metrics),
        "",
    ]
    report = data.sensitivity
    if report is not None:
        verdict = (
            f"лидер **{report.base_leader}** устойчив"
            if report.stable
            else f"лидер **{report.base_leader}** зависит от весов"
        )
        mc = report.monte_carlo
        shares = ", ".join(f"{c}: {s:.1%}" for c, s in sorted(mc.first_place_share.items()))
        parts += [
            "#### Чувствительность к весам",
            "",
            f"Базовое ранжирование: {' > '.join(report.base_ranking)}; {verdict}.",
            f"Случайные веса ({mc.runs} наборов): доля первых мест — {shares}; "
            f"τ Кендалла к базовому — в среднем {mc.mean_tau:.2f}, минимум {mc.min_tau:.2f}.",
        ]
        if report.leader_changes_in:
            parts.append(f"Лидер меняется в сценариях: {', '.join(report.leader_changes_in)}.")
        parts += [
            "",
            md_table(exports.sensitivity_table(report)),
            "",
            f"![Доля первых мест при случайных весах]({prefix}-montecarlo.svg)",
            "",
        ]
    if data.recommendations:
        parts += ["#### Рекомендации", "", *[f"- {text}" for text in data.recommendations], ""]
    parts += [
        "Файлы: "
        + ", ".join(
            f"[{name}]({prefix}-{name})"
            for name in ("runs.csv", "metrics.csv", "sensitivity.csv", "montecarlo.csv")
        ),
        marker(data.experiment_id, "end"),
    ]
    return "\n".join(parts) + "\n"


def splice_section(document: str, section: str, experiment_id: int) -> str:
    """Заменяет раздел эксперимента между маркерами или дописывает его в конец."""
    begin, end = marker(experiment_id, "begin"), marker(experiment_id, "end")
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end) + r"\n?", re.S)
    if pattern.search(document):
        return pattern.sub(lambda _: section, document)
    return document.rstrip("\n") + "\n\n" + section


def charts(data: ResultsData) -> dict[str, str]:
    """Имя файла → SVG."""
    codes = list(data.index)
    prefix = f"exp{data.experiment_id}"
    result = {
        f"{prefix}-index.svg": svgchart.bar_chart(
            "Индекс экологичности (выше — лучше)",
            codes,
            {"индекс": [data.index[c] for c in codes]},
            y_max=1.0,
        ),
        f"{prefix}-energy-states.svg": svgchart.bar_chart(
            "Энергия объекта по состояниям узлов",
            codes,
            {
                title: [data.energy_by_state_kwh[c].get(k, 0.0) for c in codes]
                for k, title in STATE_TITLES.items()
            },
            stacked=True,
            y_label="кВт·ч",
        ),
    }
    if data.sensitivity is not None:
        shares = data.sensitivity.monte_carlo.first_place_share
        result[f"{prefix}-montecarlo.svg"] = svgchart.bar_chart(
            "Доля первых мест при случайных весах",
            list(shares),
            {"доля": [shares[c] for c in shares]},
            y_max=1.0,
        )
    return result


def write_all(data: ResultsData, out_dir: Path, doc: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"exp{data.experiment_id}"
    written: list[Path] = []

    def put(name: str, content: str | bytes) -> None:
        path = out_dir / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        written.append(path)

    put(f"{prefix}-runs.csv", to_csv(data.runs.headers, data.runs.rows))
    put(f"{prefix}-metrics.csv", to_csv(data.metrics.headers, data.metrics.rows))
    if data.sensitivity is not None:
        table = exports.sensitivity_table(data.sensitivity)
        put(f"{prefix}-sensitivity.csv", to_csv(table.headers, table.rows))
        mc = exports.monte_carlo_table(data.sensitivity)
        put(f"{prefix}-montecarlo.csv", to_csv(mc.headers, mc.rows))
    for name, svg in charts(data).items():
        put(name, svg)
    original = doc.read_text(encoding="utf-8") if doc.exists() else "# Результаты экспериментов\n"
    doc.write_text(
        splice_section(original, render_section(data), data.experiment_id), encoding="utf-8"
    )
    written.append(doc)
    return written


async def load_data(experiment_id: int) -> ResultsData:
    from app.catalog.models import NodeProfile, Tariff, Trace

    async with session_scope() as session:
        experiment = await session.get(Experiment, experiment_id)
        if experiment is None or experiment.status != "done":
            raise SystemExit("Эксперимент не найден или не завершён.")
        comparison = await service.load_comparison(session, experiment)
        values = await service.load_run_values(session, experiment)
        report = await service.load_sensitivity(session, experiment)
        trace = await session.get(Trace, experiment.trace_id)
        profile = await session.get(NodeProfile, experiment.node_profile_id)
        tariff = await session.get(Tariff, experiment.tariff_id)
        limit = experiment.jobs_limit
        scope = f"первые {limit} заданий" if limit else "все задания"
        params = {
            "трасса": f"{trace.name if trace else '?'} ({scope})",
            "профиль узла": (
                f"{profile.name} ({profile.cores} ядер)" if profile else "профиль удалён"
            ),
            "узлов": str(experiment.node_count),
            "тариф": tariff.name if tariff else "?",
            "PUE": str(experiment.pue),
            "seed": str(experiment.seed),
            "стратегии": ", ".join(experiment.strategies),
            "простой до выключения, с": str(experiment.params.get("idle_timeout_s")),
            "минимум включённых узлов": str(experiment.params.get("min_on")),
            "общий горизонт учёта, ч": f"{(experiment.horizon_s or 0) / 3600:.1f}",
            "удельные показатели": "экспертные заглушки (docs/metrics.md, docs/simulator.md)",
        }
        runs = comparison["runs"]
        return ResultsData(
            experiment_id=experiment.id,
            title=experiment.name,
            params=params,
            runs=exports.runs_table(runs),
            metrics=exports.metrics_table(values, service.definitions_from_snapshot(experiment)),
            sensitivity=report,
            recommendations=[r.text for r in comparison["recommendations"]],
            energy_by_state_kwh=comparison["chart"]["states"],
            index={r.strategy: r.index or 0.0 for r in runs},
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment_id", type=int)
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--doc", type=Path, default=DOC)
    args = parser.parse_args(argv)
    data = asyncio.run(load_data(args.experiment_id))
    for path in write_all(data, args.out, args.doc):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
