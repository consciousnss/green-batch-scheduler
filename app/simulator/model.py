"""Доменные типы симулятора: задания, узлы, кластер, конфигурация."""

import enum
from collections.abc import Sequence
from dataclasses import dataclass

from app.simulator.errors import SimulationError
from app.simulator.tariff import TariffModel

#: допуск сравнения моментов времени, с: SimPy считает now + (t − now),
#: в последнем знаке возможна ошибка
TIME_EPS = 1e-6


class NodeState(enum.StrEnum):
    OFF = "off"
    BOOTING = "booting"
    IDLE = "idle"
    BUSY = "busy"
    SHUTTING_DOWN = "shutting_down"


@dataclass(frozen=True, slots=True)
class JobSpec:
    """Жёсткое (rigid) задание: `procs` ядер на всё время `runtime`.

    Планировщик знает только `requested`, фактическое время ему неизвестно."""

    id: int
    submit: float
    runtime: float
    procs: int
    requested: float
    deadline: float | None = None
    deferrable: bool = False
    command_hash: str | None = None

    def __post_init__(self) -> None:
        if self.submit < 0 or self.runtime <= 0 or self.requested <= 0 or self.procs < 1:
            raise SimulationError(f"Задание {self.id}: некорректные параметры.")


@dataclass(frozen=True, slots=True)
class NodeProfileSpec:
    name: str
    cores: int
    p_idle_w: float
    p_max_w: float
    p_off_w: float
    p_boot_w: float
    boot_s: float
    shutdown_s: float

    def __post_init__(self) -> None:
        if self.cores < 1 or self.boot_s < 0 or self.shutdown_s < 0:
            raise SimulationError(f"Профиль «{self.name}»: некорректные ядра или времена.")
        if not 0 <= self.p_off_w <= self.p_idle_w <= self.p_max_w or self.p_boot_w < 0:
            raise SimulationError(f"Профиль «{self.name}»: ожидается P выкл ≤ P простоя ≤ P макс.")


@dataclass(frozen=True, slots=True)
class ClusterConfig:
    """Кластер: группы узлов одного профиля и PUE объекта (E = E_IT · PUE)."""

    groups: tuple[tuple[NodeProfileSpec, int], ...]
    pue: float = 1.0

    def __post_init__(self) -> None:
        if not self.groups or any(count < 1 for _, count in self.groups):
            raise SimulationError("Кластер должен содержать хотя бы один узел.")
        if self.pue < 1.0:
            raise SimulationError("PUE не может быть меньше 1.")

    def node_profiles(self) -> list[NodeProfileSpec]:
        return [profile for profile, count in self.groups for _ in range(count)]

    @property
    def total_cores(self) -> int:
        return sum(p.cores * n for p, n in self.groups)


@dataclass(frozen=True, slots=True)
class SimConfig:
    cluster: ClusterConfig
    tariff: TariffModel
    #: сколько узлов включено в начале (None — все); остальные выключены
    initial_on: int | None = None
    #: сид сохраняется в результате; сам симулятор детерминирован и случайности не использует
    seed: int = 0
    #: общий горизонт учёта энергии, с. Если он позже завершения последнего задания, симуляция
    #: продолжается: планировщик работает (S2+ выключает узлы), энергия считается до горизонта.
    #: Нужен для честного сравнения стратегий с разной длительностью (S4 сдвигает задания).
    horizon: float | None = None


def validate_jobs(jobs: Sequence[JobSpec], config: SimConfig) -> None:
    ids = [j.id for j in jobs]
    if len(set(ids)) != len(ids):
        raise SimulationError("Идентификаторы заданий должны быть уникальны.")
    total = config.cluster.total_cores
    too_big = [j.id for j in jobs if j.procs > total]
    if too_big:
        raise SimulationError(
            f"{len(too_big)} заданий требуют больше ядер, чем есть в кластере ({total}): "
            f"например, №{too_big[0]}. Уменьшите задания или увеличьте кластер."
        )
