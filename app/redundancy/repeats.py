"""Повторные вычисления: поиск повторов и синтетическая привязка входных датасетов к заданиям."""

import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class JobRec:
    id: int
    submit_ts: float
    command_hash: str | None
    input_ids: tuple[int, ...]


def find_repeats(jobs: Iterable[JobRec], hash_of: Mapping[int, str | None]) -> set[int]:
    """Идентификаторы заданий-повторов: тот же `command_hash` и то же множество SHA-256 входов.

    Входы с одинаковым содержимым считаются одним входом. Первое по времени задание в группе —
    оригинал, остальные — повторы. Задания без команды или без входов повторами не считаются.
    """
    seen: set[tuple[str, frozenset[str]]] = set()
    repeats: set[int] = set()
    for job in sorted(jobs, key=lambda j: (j.submit_ts, j.id)):
        if not job.command_hash or not job.input_ids:
            continue
        inputs = frozenset(hash_of.get(i) or f"id:{i}" for i in job.input_ids)
        key = (job.command_hash, inputs)
        if key in seen:
            repeats.add(job.id)
        else:
            seen.add(key)
    return repeats


def _pick(rng: random.Random, pool: Sequence[int], max_inputs: int) -> list[int]:
    count = min(len(pool), rng.randint(1, max_inputs))
    return sorted(rng.sample(list(pool), count))


def assign_inputs(
    jobs: Iterable[tuple[int, str | None]],
    dataset_ids: Sequence[int],
    seed: int,
    repeat_share: float,
    max_inputs: int = 2,
) -> dict[int, list[int]]:
    """Допущение модели (ADR-0011): у команды есть «обычные» входы; доля `repeat_share` заданий
    читает их, остальные — случайные из пула. Детерминировано по seed.
    """
    if not dataset_ids:
        return {}
    pool = sorted(dataset_ids)
    usual: dict[str, list[int]] = {}
    result: dict[int, list[int]] = {}
    for job_id, command in sorted(jobs):
        rng = random.Random(f"{seed}:job:{job_id}")
        if command and rng.random() < repeat_share:
            if command not in usual:
                usual[command] = _pick(random.Random(f"{seed}:cmd:{command}"), pool, max_inputs)
            result[job_id] = list(usual[command])
        else:
            result[job_id] = _pick(rng, pool, max_inputs)
    return result
