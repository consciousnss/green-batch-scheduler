"""Отладочный CLI: `python -m app.simulator run --trace data/traces/demo.swf`.

Только для разработки (UI эксперимента — этап M4). Параметры мощности и тарифа ниже —
ДЕМОНСТРАЦИОННЫЕ заглушки для отладки, а не измерения: TODO заменить профилем узла и
тарифом из каталога (источник каждого числа указывается там).
"""

import argparse
import sys
from pathlib import Path

from app.scheduling.params import StrategyParams
from app.scheduling.registry import STRATEGIES, build_scheduler
from app.simulator.engine import simulate
from app.simulator.errors import SimulationError
from app.simulator.model import ClusterConfig, JobSpec, NodeProfileSpec, SimConfig
from app.simulator.tariff import TariffModel, TariffZone

HOUR = 3600.0


def _demo_profile(cores: int) -> NodeProfileSpec:
    # TODO: демо-числа для отладки, не источник для ПЗ
    return NodeProfileSpec("demo", cores, 100.0, 300.0, 10.0, 200.0, 120.0, 30.0)


def _demo_tariff() -> TariffModel:
    # TODO: демо-тариф; рабочий тариф берётся из каталога
    zones = [TariffZone("ночь", 0, 7, 3.0), TariffZone("день", 7, 24, 6.0)]
    return TariffModel(zones, co2_kg_per_kwh=0.4)


def load_jobs(path: Path, limit: int | None, total_cores: int, seed: int) -> list[JobSpec]:
    from app.inventory.swf import SwfTraceSource, assign_deadlines  # только для CLI

    parsed = SwfTraceSource(path.read_bytes(), path.name).parse()
    assign_deadlines(parsed.jobs, seed)
    jobs = [j for j in parsed.jobs if j.procs <= total_cores]
    dropped = len(parsed.jobs) - len(jobs)
    if dropped:
        print(f"Отброшено {dropped} заданий, не помещающихся в кластер.", file=sys.stderr)
    jobs.sort(key=lambda j: j.submit_ts)
    if limit:
        jobs = jobs[:limit]
    t0 = jobs[0].submit_ts if jobs else 0.0
    return [
        JobSpec(
            id=i,
            submit=j.submit_ts - t0,
            runtime=j.runtime_s,
            procs=j.procs,
            requested=max(j.requested_time_s, j.runtime_s),
            deadline=None if j.deadline_ts is None else j.deadline_ts - t0,
            deferrable=j.deferrable,
            command_hash=j.command_hash,
        )
        for i, j in enumerate(jobs, 1)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.simulator")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="прогнать стратегии на трассе SWF")
    run.add_argument("--trace", type=Path, required=True)
    run.add_argument("--nodes", type=int, default=16)
    run.add_argument("--cores", type=int, default=16)
    run.add_argument("--pue", type=float, default=1.4)
    run.add_argument("--limit", type=int, default=None, help="первые N заданий")
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--strategies", default=",".join(STRATEGIES))
    args = parser.parse_args(argv)

    try:
        jobs = load_jobs(args.trace, args.limit, args.nodes * args.cores, args.seed)
        cluster = ClusterConfig(groups=((_demo_profile(args.cores), args.nodes),), pue=args.pue)
        base = simulate(
            SimConfig(cluster, _demo_tariff(), seed=args.seed), jobs, build_scheduler("S1")
        )
        horizon = base.makespan + HOUR  # общий горизонт для честного сравнения
        print(
            f"{'Стратегия':<10}{'кВт·ч':>12}{'руб':>12}{'ожид., с':>12}{'простой':>10}{'дедл.':>8}"
        )
        for code in args.strategies.split(","):
            config = SimConfig(cluster, _demo_tariff(), seed=args.seed, horizon=horizon)
            r = simulate(config, jobs, build_scheduler(code.strip(), StrategyParams()))
            print(
                f"{code:<10}{r.energy_kwh:>12.1f}{r.cost_rub:>12.1f}{r.mean_wait_s:>12.0f}"
                f"{r.idle_share:>10.1%}{r.deadline_miss_share:>8.1%}"
            )
    except (SimulationError, ValueError, OSError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0
