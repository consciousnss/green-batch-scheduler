"""Сценарий для защиты: full → изменения → incremental → «авария» → restore → сверка хешей.

Файлы датасетов — отдельный учебный каталог `data/backup-demo`, рабочие данные не затрагиваются.
БД только читается (дамп), восстановление идёт в новую БД `restore_demo_<время>`.
"""

import asyncio
import base64
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete

from app.audit.listeners import install as install_audit
from app.backup import service
from app.backup.models import Backup
from app.backup.service import scan_datasets
from app.backup.targets import LocalTarget
from app.core.clock import SystemClock
from app.core.config import get_settings
from app.core.db import session_scope

DEMO_DIR = Path("data/backup-demo")


def _line(title: str, value: object) -> None:
    print(f"  {title:<38} {value}")


async def main() -> int:
    install_audit()
    settings = get_settings()
    key = settings.backup_key or base64.b64encode(os.urandom(32)).decode()
    shutil.rmtree(DEMO_DIR, ignore_errors=True)
    datasets = DEMO_DIR / "datasets"
    (datasets / "raw").mkdir(parents=True)
    for i in range(5):
        (datasets / "raw" / f"file{i}.csv").write_text(f"{i};" * 2000)
    (datasets / "readme.txt").write_text("демонстрация резервного копирования\n")
    demo = settings.model_copy(
        update={"backup_key": key, "backup_dir": DEMO_DIR / "backups", "datasets_dir": datasets}
    )
    target = LocalTarget(DEMO_DIR / "backups")
    clock = SystemClock()

    print("1. Полная копия")
    async with session_scope() as session:
        full = await service.run_backup(session, "full", clock=clock, target=target, settings=demo)
        _line("копия", f"{full.uid}, записей {full.entries_count}, {full.size_bytes} Б")

    print("2. Изменения: правка, добавление, удаление файлов")
    (datasets / "raw" / "file0.csv").write_text("изменено\n")
    (datasets / "raw" / "new.csv").write_text("новый файл\n")
    (datasets / "readme.txt").unlink()
    expected = {p: i.sha256 for p, i in scan_datasets(datasets).items()}

    print("3. Инкрементальная копия")
    await asyncio.sleep(1.1)  # другое имя копии (метка времени с точностью до секунды)
    async with session_scope() as session:
        incr = await service.run_backup(
            session, "incremental", clock=clock, target=target, settings=demo
        )
        _line(
            "копия",
            f"{incr.uid}, записей {incr.entries_count} (в полной было {full.entries_count})",
        )
        verified = await service.verify_backup(session, incr.uid, target=target, settings=demo)
        _line("проверка цепочки", "хеши совпали" if verified.ok else verified.problems)

    print("4. «Авария»: каталог датасетов удалён")
    shutil.rmtree(datasets)

    print("5. Восстановление в отдельный каталог и новую БД")
    db_name = f"restore_demo_{datetime.now(UTC):%Y%m%d%H%M%S}"
    restored = await service.restore_backup(
        incr.uid, target_dir=DEMO_DIR / "restored", target_db=db_name, target=target, settings=demo
    )
    _line("файлов проверено", restored.files_checked)
    _line("таблиц БД проверено", restored.tables_checked)
    _line("новая БД", db_name)

    actual = {p: i.sha256 for p, i in scan_datasets(DEMO_DIR / "restored" / "datasets").items()}
    same = actual == expected and restored.ok
    print(
        "6. Сверка хешей с состоянием на момент инкрементальной копии:",
        "ВСЕ СОВПАЛИ" if same else "РАСХОЖДЕНИЕ",
    )
    print(f"   БД {db_name} можно удалить командой DROP DATABASE {db_name};")
    async with session_scope() as session:  # учебные копии не должны попадать в список рабочих
        await session.execute(delete(Backup).where(Backup.uid.in_([full.uid, incr.uid])))
        await session.commit()
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
