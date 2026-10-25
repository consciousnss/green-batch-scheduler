"""Интерфейс между движком симуляции и планировщиками (стратегиями)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.simulator.model import JobSpec, NodeProfileSpec, NodeState
from app.simulator.tariff import TariffModel

# --- Действия планировщика -------------------------------------------------


@dataclass(frozen=True, slots=True)
class Start:
    """Запустить задание; allocation — пары (id узла, число ядер), сумма равна procs."""

    job_id: int
    allocation: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class PowerOn:
    node_id: int


@dataclass(frozen=True, slots=True)
class PowerOff:
    node_id: int


@dataclass(frozen=True, slots=True)
class Hold:
    """Удерживать задание до момента `until` (движок разбудит планировщик в этот момент)."""

    job_id: int
    until: float


@dataclass(frozen=True, slots=True)
class WakeAt:
    """Вызвать планировщик в заданный момент (например, по таймеру простоя)."""

    time: float


Action = Start | PowerOn | PowerOff | Hold | WakeAt

# --- События ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class JobArrived:
    job_id: int


@dataclass(frozen=True, slots=True)
class JobFinished:
    job_id: int


@dataclass(frozen=True, slots=True)
class NodeReady:
    node_id: int


@dataclass(frozen=True, slots=True)
class NodeOff:
    node_id: int


@dataclass(frozen=True, slots=True)
class Wake:
    pass


SimEvent = JobArrived | JobFinished | NodeReady | NodeOff | Wake

# --- Состояние кластера (только чтение) -------------------------------------


class NodeView(Protocol):
    @property
    def id(self) -> int: ...
    @property
    def profile(self) -> NodeProfileSpec: ...
    @property
    def state(self) -> NodeState: ...
    @property
    def used_cores(self) -> int: ...
    @property
    def idle_since(self) -> float | None: ...
    @property
    def ready_at(self) -> float | None: ...
    @property
    def cores(self) -> int: ...
    @property
    def free_cores(self) -> int:
        """Свободные ядра; у выключенных, загружающихся и выключающихся узлов — 0."""
        ...


@dataclass(frozen=True, slots=True)
class RunningView:
    job: JobSpec
    start: float
    #: start + requested: оценка пользователя, планировщик не знает фактического времени
    expected_end: float
    allocation: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class ClusterState:
    """Снимок состояния без копирования: коллекции нельзя изменять из планировщика."""

    now: float
    nodes: Sequence[NodeView]
    queue: Sequence[JobSpec]  # ожидающие задания в порядке поступления
    running: Sequence[RunningView]
    held: Mapping[int, float]  # job_id → до какого времени удерживается
    tariff: TariffModel


class Scheduler(Protocol):
    name: str

    def on_event(self, state: ClusterState, event: SimEvent) -> list[Action]: ...
