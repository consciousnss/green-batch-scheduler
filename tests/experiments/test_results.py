import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.auth import seed
from app.experiments import results, svgchart
from app.experiments.exports import Table
from app.experiments.models import Experiment
from app.experiments.sensitivity import run_sensitivity
from app.toxicity.metrics import GROUP_A, MetricDef
from tests.conftest import run, with_session
from tests.experiments.test_service import Progress, _create, _execute, _prepare


def _ids() -> dict[str, int]:
    run(seed.seed_catalog())
    return _prepare()


def synthetic(strategies: tuple[str, ...] = ("S0", "S1")) -> results.ResultsData:
    defs = [MetricDef("a", GROUP_A, "A", "", 0.0, 1.0, 1.0)]
    values = {c: {"a": 0.9 - 0.3 * i} for i, c in enumerate(strategies)}
    report = run_sensitivity(values, "S0", defs, runs=20) if len(strategies) > 1 else None
    table = Table(("Стратегия", "Индекс"), [(c, 0.5) for c in strategies])
    return results.ResultsData(
        experiment_id=7,
        title="тест | с чертой",
        params={"seed": "42"},
        runs=table,
        metrics=table,
        sensitivity=report,
        recommendations=["Перейти на S1"],
        energy_by_state_kwh={c: {"busy": 1.0, "idle": 0.5} for c in strategies},
        index={c: 0.5 for c in strategies},
    )


def test_svg_charts_are_well_formed_xml() -> None:
    plain = svgchart.bar_chart("Заголовок <&>", ["S0", "S1"], {"a": [0.2, 0.9]}, y_max=1.0)
    stacked = svgchart.bar_chart(
        "x", ["S0"], {"a": [1.0], "b": [2.0]}, stacked=True, y_label="кВт·ч"
    )
    empty = svgchart.bar_chart("пусто", [], {})
    for svg in (plain, stacked, empty):
        assert ET.fromstring(svg).tag.endswith("svg")
    assert "&lt;&amp;&gt;" in plain


def test_splice_replaces_section_and_keeps_manual_text() -> None:
    section_a = results.render_section(synthetic())
    doc = "# Результаты\n\nВывод автора.\n"
    first = results.splice_section(doc, section_a, 7)
    assert "Вывод автора." in first and first.count(results.marker(7, "begin")) == 1
    changed = section_a.replace("Перейти на S1", "Перейти на S9")
    second = results.splice_section(first + "\nПосле.\n", changed, 7)
    assert "S9" in second and "S1" not in second.split("Рекомендации")[1].split("Файлы")[0]
    assert second.count(results.marker(7, "begin")) == 1 and "После." in second
    other = results.render_section(replace(synthetic(), experiment_id=8))
    both = results.splice_section(second, other, 8)
    assert results.marker(7, "begin") in both and results.marker(8, "begin") in both


def test_markdown_escapes_pipes_in_cells() -> None:
    table = Table(("a",), [("x|y",), (None,)])
    assert "x\\|y" in results.md_table(table) and "| — |" in results.md_table(table)


def test_single_strategy_writes_without_sensitivity(tmp_path: Path) -> None:
    data = synthetic(("S0",))
    written = results.write_all(data, tmp_path / "out", tmp_path / "results.md")
    names = {p.name for p in written}
    assert "exp7-runs.csv" in names and "exp7-sensitivity.csv" not in names
    assert "Чувствительность" not in (tmp_path / "results.md").read_text(encoding="utf-8")


def test_write_all_is_idempotent(tmp_path: Path) -> None:
    data = synthetic()
    results.write_all(data, tmp_path / "out", tmp_path / "results.md")
    once = (tmp_path / "results.md").read_text(encoding="utf-8")
    results.write_all(data, tmp_path / "out", tmp_path / "results.md")
    assert (tmp_path / "results.md").read_text(encoding="utf-8") == once
    for svg in (tmp_path / "out").glob("*.svg"):
        ET.fromstring(svg.read_text(encoding="utf-8"))


def test_loads_a_real_experiment(tmp_path: Path) -> None:
    experiment_id = _create(_ids())
    _execute(experiment_id, Progress())
    data = run(results.load_data(experiment_id))
    assert list(data.index) == ["S0", "S1", "S2", "S3", "S4"]
    assert data.sensitivity is not None and data.params["seed"]
    results.write_all(data, tmp_path / "out", tmp_path / "results.md")
    assert "Итоги по стратегиям" in (tmp_path / "results.md").read_text(encoding="utf-8")


def test_unfinished_experiment_is_rejected() -> None:
    experiment_id = _create(_ids())

    @with_session
    async def pending(s: Any) -> None:
        (await s.get(Experiment, experiment_id)).status = "pending"
        await s.commit()

    pending()
    with pytest.raises(SystemExit):
        run(results.load_data(experiment_id))
