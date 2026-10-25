"""Общий контекст одного вызова планировщика."""

from dataclasses import dataclass, field

from app.simulator.api import (
    Action,
    ClusterState,
    NodeView,
    PowerOn,
    RunningView,
    Start,
)
from app.simulator.model import JobSpec


@dataclass
class Context:
    """Рабочая копия состояния на время одного решения (планировщик не меняет `state`)."""

    state: ClusterState
    actions: list[Action] = field(default_factory=list)
    #: ожидающие задания в порядке поступления, без удерживаемых
    queue: list[JobSpec] = field(default_factory=list)
    #: свободные ядра включённых узлов: id → ядра
    free: dict[int, int] = field(default_factory=dict)
    #: когда освободятся ядра: (время, ядра) — загружающиеся узлы и узлы, включаемые сейчас
    boot_events: list[tuple[float, int]] = field(default_factory=list)
    #: задания, запущенные в этом же решении
    started: list[RunningView] = field(default_factory=list)
    powered_off: set[int] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.queue = list(self.state.queue)
        self.free = {n.id: n.free_cores for n in self.state.nodes if n.free_cores > 0}
        self.boot_events = [
            (n.ready_at, n.cores) for n in self.state.nodes if n.ready_at is not None
        ]

    @property
    def now(self) -> float:
        return self.state.now

    @property
    def free_total(self) -> int:
        return sum(self.free.values())

    def node(self, node_id: int) -> NodeView:
        return self.state.nodes[node_id]

    def start(self, job: JobSpec, allocation: tuple[tuple[int, int], ...]) -> None:
        for node_id, cores in allocation:
            self.free[node_id] -= cores
            if self.free[node_id] == 0:
                del self.free[node_id]
        self.queue.remove(job)
        self.actions.append(Start(job.id, allocation))
        self.started.append(RunningView(job, self.now, self.now + job.requested, allocation))

    def power_on(self, node: NodeView) -> None:
        self.actions.append(PowerOn(node.id))
        self.boot_events.append((self.now + node.profile.boot_s, node.cores))
