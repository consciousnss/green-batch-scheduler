"""Импорт трасс в формате SWF (Standard Workload Format, Parallel Workloads Archive)."""

import gzip
import hashlib
import random
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.core.errors import ValidationFailed

# Индексы полей SWF (0-based; в описании формата нумерация с 1)
F_JOB, F_SUBMIT, F_RUN, F_ALLOC, F_REQ_PROCS, F_REQ_TIME, F_STATUS, F_USER, F_EXE = (
    0,
    1,
    3,
    4,
    7,
    8,
    10,
    11,
    13,
)
STATUS_CANCELLED = 5


@dataclass
class ParsedJob:
    external_id: int
    submit_ts: float
    runtime_s: float
    procs: int
    requested_time_s: float
    command_hash: str | None
    deadline_ts: float | None = None
    deferrable: bool = False


@dataclass
class ParsedTrace:
    jobs: list[ParsedJob]
    report: dict[str, object] = field(default_factory=dict)


def _num(raw: str) -> float:
    return float(raw)


def parse_swf(lines: Iterable[str]) -> ParsedTrace:
    """Разбор строк SWF. Некорректные строки отбрасываются; причины считаются в отчёте."""
    dropped = {"bad_format": 0, "bad_runtime": 0, "bad_procs": 0, "bad_submit": 0, "cancelled": 0}
    requested_filled = 0
    total = 0
    jobs: list[ParsedJob] = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        total += 1
        parts = line.split()
        if len(parts) < 12:
            dropped["bad_format"] += 1
            continue
        try:
            external_id = int(_num(parts[F_JOB]))
            submit = _num(parts[F_SUBMIT])
            runtime = _num(parts[F_RUN])
            alloc = int(_num(parts[F_ALLOC]))
            req_procs = int(_num(parts[F_REQ_PROCS]))
            req_time = _num(parts[F_REQ_TIME])
            status = int(_num(parts[F_STATUS]))
            user = int(_num(parts[F_USER]))
            exe = int(_num(parts[F_EXE])) if len(parts) > F_EXE else -1
        except ValueError:
            dropped["bad_format"] += 1
            continue
        if submit < 0:
            dropped["bad_submit"] += 1
        elif runtime <= 0:
            dropped["bad_runtime"] += 1
        elif status == STATUS_CANCELLED:
            dropped["cancelled"] += 1
        else:
            procs = alloc if alloc > 0 else req_procs
            if procs <= 0:
                dropped["bad_procs"] += 1
                continue
            if req_time <= 0:
                req_time = runtime  # запрошенное время неизвестно — берём фактическое
                requested_filled += 1
            command_hash = (
                hashlib.sha256(f"{user}:{exe}".encode()).hexdigest()
                if exe > 0 and user >= 0
                else None
            )
            jobs.append(ParsedJob(external_id, submit, runtime, procs, req_time, command_hash))
    report: dict[str, object] = {
        "total_lines": total,
        "jobs": len(jobs),
        "dropped": dropped,
        "dropped_total": sum(dropped.values()),
        "requested_time_filled": requested_filled,
    }
    return ParsedTrace(jobs, report)


def assign_deadlines(jobs: list[ParsedJob], seed: int, deferrable_share: float = 0.5) -> None:
    """Синтетика с seed: дедлайн = submit + k·max(requested, runtime), k ~ U[1.5; 4].

    Часть заданий (`deferrable_share`) помечается откладываемыми."""
    rng = random.Random(seed)
    for job in jobs:
        k = rng.uniform(1.5, 4.0)
        job.deadline_ts = job.submit_ts + k * max(job.requested_time_s, job.runtime_s)
        job.deferrable = rng.random() < deferrable_share


class SwfTraceSource:
    """Источник трассы заданий. В отличие от `SourceConnector`, выдаёт задания, а не объекты."""

    kind = "swf"

    def __init__(self, data: bytes, filename: str = "") -> None:
        self.data = data
        self.filename = filename

    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def parse(self) -> ParsedTrace:
        raw = self.data
        if raw[:2] == b"\x1f\x8b":  # gzip
            try:
                raw = gzip.decompress(raw)
            except (OSError, EOFError):
                raise ValidationFailed("Файл gzip повреждён.") from None
        text = raw.decode("utf-8", errors="replace")
        parsed = parse_swf(text.splitlines())
        if not parsed.jobs:
            raise ValidationFailed(
                "В файле не найдено ни одного корректного задания. Проверьте формат SWF."
            )
        return parsed
