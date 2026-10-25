import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_task_module_alone_registers_all_referenced_tables() -> None:
    """Регресс: воркер импортирует только app.experiments.tasks; внешние ключи должны резолвиться."""
    code = (
        "import app.experiments.tasks\n"
        "from app.core.db import Base\n"
        "from sqlalchemy.schema import sort_tables\n"
        "sort_tables(Base.metadata.tables.values())\n"
        "from sqlalchemy import create_mock_engine\n"
        "t = Base.metadata.tables\n"
        "assert {'auth.users', 'catalog.traces', 'sim.experiments', 'eco.recommendations'} <= set(t)\n"
        "for table in t.values():\n"
        "    for fk in table.foreign_keys:\n"
        "        fk.column\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=".",
        env={"PYTHONPATH": "."},
        check=False,
    )
    assert result.returncode == 0, result.stderr[-800:]
