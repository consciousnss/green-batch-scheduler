"""Импорт трасс SWF из каталога `data/traces` в каталог системы (`make import-traces`).

Уже импортированные файлы (по SHA-256) пропускаются, поэтому команду можно запускать повторно.
"""

import asyncio
import sys
from pathlib import Path

from app.audit import listeners
from app.auth import models as _auth_models  # noqa: F401  (регистрирует таблицы для внешних ключей)
from app.core.db import session_scope
from app.core.errors import AppError, Conflict
from app.inventory import service

TRACES_DIR = Path("data/traces")
PATTERNS = ("*.swf", "*.swf.gz")


def list_traces(directory: Path) -> list[Path]:
    """Файлы SWF; распакованный `x.swf` пропускается, если рядом есть архив `x.swf.gz`.

    Содержимое одно, а SHA-256 файлов различается, поэтому без этого трасса импортировалась бы дважды.
    """
    found = {p for pattern in PATTERNS for p in directory.glob(pattern)}
    return sorted(
        p for p in found if not (p.suffix == ".swf" and p.with_name(p.name + ".gz") in found)
    )


async def import_dir(directory: Path, seed: int = 42, share: float = 0.5) -> dict[str, str]:
    """Возвращает {имя файла: результат}; ошибка одного файла не мешает остальным."""
    results: dict[str, str] = {}
    for path in await asyncio.to_thread(list_traces, directory):
        try:
            async with session_scope() as session:
                trace = await service.import_trace(
                    session,
                    path.name,
                    await asyncio.to_thread(path.read_bytes),
                    seed=seed,
                    deferrable_share=share,
                )
                await session.commit()
                results[path.name] = f"импортирована: заданий {trace.jobs_count}"
        except Conflict:
            results[path.name] = "уже импортирована"
        except AppError as exc:
            results[path.name] = f"ошибка: {exc.message}"
    return results


def main() -> int:
    if not TRACES_DIR.is_dir():
        print("Каталог data/traces не найден: выполните `make trace`.", file=sys.stderr)
        return 1
    listeners.install()
    results = asyncio.run(import_dir(TRACES_DIR))
    for name, result in results.items():
        print(f"{name}: {result}")
    if not results:
        print("Файлов SWF нет: выполните `make trace`.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
