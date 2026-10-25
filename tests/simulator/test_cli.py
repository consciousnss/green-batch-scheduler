from pathlib import Path

import pytest

from app.simulator.cli import load_jobs, main

SWF = """; Version: 2.2
1 0 0 100 2 -1 -1 2 200 -1 1 4 1 2 1 1 -1 -1
2 50 0 300 4 -1 -1 4 400 -1 1 4 1 2 1 1 -1 -1
3 60 0 300 64 -1 -1 64 400 -1 1 4 1 2 1 1 -1 -1
"""


@pytest.fixture
def trace(tmp_path: Path) -> Path:
    path = tmp_path / "t.swf"
    path.write_text(SWF)
    return path


def test_load_jobs_drops_oversized_and_shifts_time(trace: Path) -> None:
    jobs = load_jobs(trace, None, total_cores=16, seed=1)
    assert [j.id for j in jobs] == [1, 2] and jobs[0].submit == 0 and jobs[1].submit == 50
    assert all(j.deadline is not None and j.deadline > j.submit for j in jobs)


def test_cli_runs_all_strategies(trace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["run", "--trace", str(trace), "--nodes", "2", "--cores", "8"])
    out = capsys.readouterr().out
    assert code == 0 and all(f"S{i}" in out for i in range(5))


def test_cli_reports_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--trace", str(tmp_path / "none.swf")]) == 1
    assert "Ошибка" in capsys.readouterr().err
