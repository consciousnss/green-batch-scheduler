"""Генератор синтетической нагрузки с seed: пуассоновский поток заданий (тесты, стресс-сценарии)."""

import math
import random

from app.simulator.errors import SimulationError
from app.simulator.model import JobSpec


def generate_poisson_jobs(
    count: int,
    *,
    seed: int,
    mean_interarrival_s: float,
    median_runtime_s: float = 600.0,
    runtime_sigma: float = 1.0,
    max_procs: int = 16,
    deferrable_share: float = 0.5,
    estimate_range: tuple[float, float] = (1.0, 3.0),
    deadline_range: tuple[float, float] = (1.5, 4.0),
) -> list[JobSpec]:
    """Поток с экспоненциальными интервалами, логнормальным временем, степенями двойки для ядер.

    Дедлайн = submit + k · max(requested, runtime), k ~ U[deadline_range] (docs/simulator.md).
    """
    if count < 0 or mean_interarrival_s <= 0 or max_procs < 1:
        raise SimulationError("Некорректные параметры генератора нагрузки.")
    rng = random.Random(seed)
    sizes = [1 << i for i in range(max_procs.bit_length()) if (1 << i) <= max_procs]
    jobs: list[JobSpec] = []
    t = 0.0
    for job_id in range(1, count + 1):
        t += rng.expovariate(1.0 / mean_interarrival_s)
        runtime = max(1.0, round(rng.lognormvariate(math.log(median_runtime_s), runtime_sigma)))
        requested = math.ceil(runtime * rng.uniform(*estimate_range))
        k = rng.uniform(*deadline_range)
        jobs.append(
            JobSpec(
                id=job_id,
                submit=round(t),
                runtime=runtime,
                procs=rng.choice(sizes),
                requested=float(requested),
                deadline=round(t) + k * max(requested, runtime),
                deferrable=rng.random() < deferrable_share,
            )
        )
    return jobs
