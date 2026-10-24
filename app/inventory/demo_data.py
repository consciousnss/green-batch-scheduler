"""Генератор демонстрационных данных: датасеты с заложенными проблемами и синтетическая трасса SWF.

Запуск: `make data` (или `python -m app.inventory.demo_data --help`). Всё детерминировано seed.
Заложенные дубликаты, версии, «тёмные» и аномальные файлы перечислены в `demo_manifest.json` —
по нему проверяется, что модуль избыточности (M5) находит всё, что было заложено.
"""

import argparse
import json
import math
import os
import random
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


def generate_datasets(out: Path, seed: int, now: datetime) -> dict[str, Any]:
    """Создаёт дерево файлов в `out` и возвращает манифест заложенных проблем."""
    rng = random.Random(seed)
    manifest: dict[str, Any] = {
        "seed": seed,
        "duplicate_groups": [],
        "version_groups": [],
        "dark_files": [],
        "anomalies": {"zero_size": [], "future_mtime": []},
    }

    def put(rel: str, data: bytes, age_days: int) -> str:
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        ts = (now - timedelta(days=age_days)).timestamp()
        os.utime(path, (ts, ts))
        return rel

    def blob(kb: int) -> bytes:
        return rng.randbytes(kb * 1024)

    # Сырые данные датчиков: уникальные файлы, свежие
    raw = {}
    for month in range(1, 7):
        rel = f"raw/sensors_2026_{month:02d}.csv"
        raw[month] = blob(rng.randint(40, 200))
        put(rel, raw[month], age_days=rng.randint(1, 20))

    # Полные дубликаты (одинаковое содержимое — разные имена и каталоги)
    for month, copies in (
        (1, ["processed/sensors_2026_01_copy.csv"]),
        (2, ["archive_old/sensors_2026_02.csv", "processed/s02.csv"]),
    ):
        group = [f"raw/sensors_2026_{month:02d}.csv"]
        for rel in copies:
            put(rel, raw[month], age_days=rng.randint(30, 120))
            group.append(rel)
        manifest["duplicate_groups"].append(sorted(group))

    # Версии одного набора: похожее имя и размер, разное содержимое
    base = blob(120)
    group = []
    for v in (1, 2, 3):
        data = bytearray(base)
        for _ in range(50):
            data[rng.randrange(len(data))] = rng.randrange(256)
        group.append(put(f"models/forecast_v{v}.pkl", bytes(data), age_days=60 - 20 * v))
    manifest["version_groups"].append(group)
    report = blob(30)
    group = [
        put("results/report_final.csv", report + b"v1", age_days=90),
        put("results/report_final_v2.csv", report + b"v2", age_days=45),
    ]
    manifest["version_groups"].append(group)

    # «Тёмные» данные: давно не изменялись и не читались
    for rel in ("legacy/telemetry_2023.bin", "legacy/old_export.csv", "tmp/scratch_2024.dat"):
        manifest["dark_files"].append(
            put(rel, blob(rng.randint(30, 90)), age_days=rng.randint(500, 900))
        )

    # Свежие уникальные результаты и логи
    for i in range(1, 5):
        put(f"results/run_{i:03d}.parquet", blob(rng.randint(20, 80)), age_days=rng.randint(1, 10))
    for i in range(1, 4):
        put(f"logs/job_{i}.log", rng.randbytes(2048), age_days=i)
    put("README.txt", b"Demo dataset catalog\n", age_days=5)

    # Аномалии качества: нулевой размер и дата изменения в будущем
    manifest["anomalies"]["zero_size"].append(put("raw/empty.csv", b"", age_days=3))
    manifest["anomalies"]["future_mtime"].append(put("raw/from_future.csv", blob(10), age_days=-30))
    return manifest


def generate_swf(path: Path, seed: int, jobs: int = 2000) -> dict[str, int]:
    """Небольшая синтетическая трасса в формате SWF, с заложенными некорректными строками."""
    rng = random.Random(seed)
    lines = [
        "; Version: 2.2",
        "; Computer: синтетическая демо-трасса (не реальные измерения)",
        f"; MaxJobs: {jobs}",
        "; MaxProcs: 64",
    ]
    t = 0.0
    planted = {"bad_runtime": 0, "bad_procs": 0, "cancelled": 0, "bad_format": 0}
    for n in range(1, jobs + 1):
        t += rng.expovariate(1 / 40)  # пуассоновский поток, в среднем 1 задание в 40 с
        runtime = max(1, int(rng.lognormvariate(math.log(600), 1.2)))
        procs = rng.choice([1, 2, 4, 8, 16, 32])
        requested = int(runtime * rng.uniform(1.0, 3.0)) + 1
        user, exe = rng.randint(1, 20), rng.randint(1, 8)
        status, run_field, procs_field = 1, runtime, procs
        roll = rng.random()
        if roll < 0.005:
            run_field = -1
            planted["bad_runtime"] += 1
        elif roll < 0.010:
            procs_field = -1
            planted["bad_procs"] += 1
            lines.append(_swf_row(n, t, run_field, procs_field, -1, requested, status, user, exe))
            continue
        elif roll < 0.015:
            status = 5
            planted["cancelled"] += 1
        elif roll < 0.018:
            lines.append(f"{n} {int(t)} oops")
            planted["bad_format"] += 1
            continue
        lines.append(
            _swf_row(n, t, run_field, procs_field, procs_field, requested, status, user, exe)
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return planted


def _swf_row(
    n: int,
    submit: float,
    run: int,
    alloc: int,
    req_procs: int,
    req_time: int,
    status: int,
    user: int,
    exe: int,
) -> str:
    # 18 полей SWF; неиспользуемые = -1
    fields = [
        n,
        int(submit),
        0,
        run,
        alloc,
        -1,
        -1,
        req_procs,
        req_time,
        -1,
        status,
        user,
        1,
        exe,
        1,
        1,
        -1,
        -1,
    ]
    return " ".join(str(f) for f in fields)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Демо-данные: датасеты и трасса SWF")
    parser.add_argument("--out", type=Path, default=Path("data/datasets"))
    parser.add_argument("--traces", type=Path, default=Path("data/traces"))
    parser.add_argument("--manifest", type=Path, default=Path("data/demo_manifest.json"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--force", action="store_true", help="пересоздать каталог датасетов")
    args = parser.parse_args(argv)

    if args.out.exists() and any(args.out.iterdir()):
        if not args.force:
            print(f"Каталог «{args.out}» не пуст. Используйте --force, чтобы пересоздать.")
            return 1
        shutil.rmtree(args.out)
    args.out.mkdir(parents=True, exist_ok=True)

    manifest = generate_datasets(args.out, args.seed, datetime.now(UTC))
    planted = generate_swf(args.traces / "demo.swf", args.seed)
    manifest["trace"] = {"file": "demo.swf", "planted_bad_rows": planted}
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Датасеты: {args.out}, трасса: {args.traces / 'demo.swf'}, манифест: {args.manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
