"""Дискретно-событийный движок кластера на SimPy.

Мощность кусочно-постоянна между событиями, поэтому энергия интегрируется точно:
перед любым изменением состояния вызывается `_advance`, который добавляет P·Δt, разбивая
интервал по границам тарифных зон.
"""

from collections.abc import Generator, Sequence
from dataclasses import dataclass

import simpy

from app.simulator.api import (
    Action,
    ClusterState,
    Hold,
    JobArrived,
    JobFinished,
    NodeOff,
    NodeReady,
    PowerOff,
    PowerOn,
    RunningView,
    Scheduler,
    SimEvent,
    Start,
    Wake,
    WakeAt,
)
from app.simulator.errors import SimulationError
from app.simulator.model import (
    TIME_EPS,
    JobSpec,
    NodeProfileSpec,
    NodeState,
    SimConfig,
    validate_jobs,
)
from app.simulator.power import node_power, state_category
from app.simulator.result import WS_PER_KWH, JobResult, SimResult

Process = Generator[simpy.Event]


class NodeRuntime:
    """Изменяемое состояние узла; для планировщика выступает как `NodeView` (только чтение)."""

    __slots__ = ("id", "idle_since", "profile", "ready_at", "state", "used_cores")

    def __init__(self, node_id: int, profile: NodeProfileSpec, state: NodeState) -> None:
        self.id = node_id
        self.profile = profile
        self.state = state
        self.used_cores = 0
        self.idle_since: float | None = 0.0 if state == NodeState.IDLE else None
        self.ready_at: float | None = None

    @property
    def cores(self) -> int:
        return self.profile.cores

    @property
    def free_cores(self) -> int:
        if self.state in (NodeState.IDLE, NodeState.BUSY):
            return self.profile.cores - self.used_cores
        return 0

    @property
    def is_on(self) -> bool:
        return self.state in (NodeState.IDLE, NodeState.BUSY)

    def power(self) -> float:
        return node_power(self.profile, self.state, self.used_cores)


@dataclass(slots=True)
class _Running:
    job: JobSpec
    start: float
    allocation: tuple[tuple[int, int], ...]

    def view(self) -> RunningView:
        return RunningView(self.job, self.start, self.start + self.job.requested, self.allocation)


class Simulation:
    def __init__(self, config: SimConfig, jobs: Sequence[JobSpec], scheduler: Scheduler) -> None:
        validate_jobs(jobs, config)
        self.config = config
        self.scheduler = scheduler
        self.tariff = config.tariff
        self._jobs = sorted(jobs, key=lambda j: (j.submit, j.id))
        self.env = simpy.Environment()

        profiles = config.cluster.node_profiles()
        on = len(profiles) if config.initial_on is None else config.initial_on
        if not 0 <= on <= len(profiles):
            raise SimulationError("initial_on выходит за пределы числа узлов.")
        self.nodes = [
            NodeRuntime(i, p, NodeState.IDLE if i < on else NodeState.OFF)
            for i, p in enumerate(profiles)
        ]
        self.queue: list[JobSpec] = []
        self.held: dict[int, float] = {}
        self._running: dict[int, _Running] = {}
        self._results: list[JobResult] = []
        self._wakes: set[float] = set()
        self._finished = False
        self._makespan = 0.0
        self._done = self.env.event()

        # учёт
        self._last_t = 0.0
        self._by_state = {"busy": 0.0, "idle": 0.0, "boot": 0.0, "off": 0.0}
        self._by_zone: dict[str, float] = {}
        self._cost = 0.0
        self._busy_core_s = 0.0
        self._on_core_s = 0.0
        self._boots = 0
        self._shutdowns = 0
        self._series: list[tuple[float, float]] = []

    # --- энергия ------------------------------------------------------------

    def _advance(self) -> None:
        now = self.env.now
        dt = now - self._last_t
        if dt <= 0:
            return
        cats = {"busy": 0.0, "idle": 0.0, "boot": 0.0, "off": 0.0}
        used = on_cores = 0
        for node in self.nodes:
            cats[state_category(node.state)] += node.power()
            used += node.used_cores
            if node.is_on:
                on_cores += node.cores
        total_w = sum(cats.values())
        for name, watts in cats.items():
            self._by_state[name] += watts * dt
        self._busy_core_s += used * dt
        self._on_core_s += on_cores * dt
        for zone, seconds in self.tariff.segments(self._last_t, now):
            ws = total_w * seconds
            self._by_zone[zone.name] = self._by_zone.get(zone.name, 0.0) + ws
            self._cost += ws * self.config.cluster.pue / WS_PER_KWH * zone.rub_per_kwh
        if not self._series or self._series[-1][1] != total_w:
            self._series.append((self._last_t, total_w))
        self._last_t = now

    # --- процессы SimPy -----------------------------------------------------

    def _arrivals(self) -> Process:
        for job in self._jobs:
            delay = job.submit - self.env.now
            if delay > 0:
                yield self.env.timeout(delay)
            self._advance()
            self.queue.append(job)
            self._decide(JobArrived(job.id))

    def _run_job(self, job: JobSpec) -> Process:
        yield self.env.timeout(job.runtime)
        self._on_finish(job.id)

    def _boot(self, node: NodeRuntime) -> Process:
        yield self.env.timeout(node.profile.boot_s)
        self._advance()
        node.state = NodeState.IDLE
        node.idle_since = self.env.now
        node.ready_at = None
        self._decide(NodeReady(node.id))

    def _shutdown(self, node: NodeRuntime) -> Process:
        yield self.env.timeout(node.profile.shutdown_s)
        self._advance()
        node.state = NodeState.OFF
        self._decide(NodeOff(node.id))

    def _wake(self, at: float) -> Process:
        yield self.env.timeout(at - self.env.now)
        self._wakes.discard(at)
        self._advance()
        self._decide(Wake())

    # --- обработчики --------------------------------------------------------

    def _on_finish(self, job_id: int) -> None:
        self._advance()
        now = self.env.now
        run = self._running.pop(job_id)
        energy = 0.0
        for node_id, cores in run.allocation:
            node = self.nodes[node_id]
            node.used_cores -= cores
            if node.used_cores == 0:
                node.state = NodeState.IDLE
                node.idle_since = now
            energy += cores * node.profile.p_max_w / node.profile.cores * run.job.runtime
        self._results.append(
            JobResult(
                job_id=job_id,
                submit=run.job.submit,
                start=run.start,
                end=now,
                procs=run.job.procs,
                allocation=run.allocation,
                energy_ws=energy,
                deadline=run.job.deadline,
            )
        )
        if len(self._results) == len(self._jobs):
            self._makespan = now
            horizon = self.config.horizon
            if horizon is None or horizon <= now:
                self._finished = True
                self._done.succeed()
                return
            # «хвост»: планировщик продолжает работать до общего горизонта
            self.env.process(self._stop_at(horizon))
        self._decide(JobFinished(job_id))

    def _stop_at(self, horizon: float) -> Process:
        yield self.env.timeout(horizon - self.env.now)
        self._advance()
        self._finished = True
        self._done.succeed()

    def _decide(self, event: SimEvent) -> None:
        if self._finished:
            return
        state = ClusterState(
            now=self.env.now,
            nodes=self.nodes,
            queue=self.queue,
            running=tuple(r.view() for r in self._running.values()),
            held=self.held,
            tariff=self.tariff,
        )
        self._apply(self.scheduler.on_event(state, event))

    # --- применение действий (с проверкой инвариантов) ----------------------

    def _apply(self, actions: list[Action]) -> None:
        for action in actions:
            if isinstance(action, Start):
                self._start(action)
            elif isinstance(action, PowerOn):
                self._power_on(action.node_id)
            elif isinstance(action, PowerOff):
                self._power_off(action.node_id)
            elif isinstance(action, Hold):
                self._hold(action)
            elif isinstance(action, WakeAt):
                self._schedule_wake(action.time)

    def _start(self, action: Start) -> None:
        job = next((j for j in self.queue if j.id == action.job_id), None)
        if job is None:
            raise SimulationError(f"Запуск задания {action.job_id}, которого нет в очереди.")
        held_until = self.held.get(job.id)
        if held_until is not None and held_until > self.env.now + TIME_EPS:
            raise SimulationError(f"Запуск задания {job.id}, удерживаемого до {held_until}.")
        if sum(c for _, c in action.allocation) != job.procs:
            raise SimulationError(f"Задание {job.id}: размещено не то число ядер.")
        seen: set[int] = set()
        for node_id, cores in action.allocation:
            node = self.nodes[node_id]
            if node_id in seen or cores < 1 or cores > node.free_cores:
                raise SimulationError(
                    f"Задание {job.id}: на узле {node_id} нет {cores} свободных ядер."
                )
            seen.add(node_id)
        for node_id, cores in action.allocation:
            node = self.nodes[node_id]
            node.used_cores += cores
            node.state = NodeState.BUSY
            node.idle_since = None
        self.queue.remove(job)
        self.held.pop(job.id, None)
        self._running[job.id] = _Running(job, self.env.now, action.allocation)
        self.env.process(self._run_job(job))

    def _power_on(self, node_id: int) -> None:
        node = self.nodes[node_id]
        if node.state != NodeState.OFF:
            raise SimulationError(f"Включение узла {node_id} в состоянии «{node.state}».")
        node.state = NodeState.BOOTING
        node.ready_at = self.env.now + node.profile.boot_s
        self._boots += 1
        self.env.process(self._boot(node))

    def _power_off(self, node_id: int) -> None:
        node = self.nodes[node_id]
        if node.state != NodeState.IDLE or node.used_cores:
            raise SimulationError(f"Выключение узла {node_id}: он занят или не включён.")
        node.state = NodeState.SHUTTING_DOWN
        node.idle_since = None
        self._shutdowns += 1
        self.env.process(self._shutdown(node))

    def _hold(self, action: Hold) -> None:
        if not any(j.id == action.job_id for j in self.queue):
            raise SimulationError(f"Удержание задания {action.job_id}, которого нет в очереди.")
        if action.until <= self.env.now:
            raise SimulationError("Удержание должно заканчиваться в будущем.")
        self.held[action.job_id] = action.until
        self._schedule_wake(action.until)

    def _schedule_wake(self, at: float) -> None:
        if at > self.env.now and at not in self._wakes:
            self._wakes.add(at)
            self.env.process(self._wake(at))

    # --- запуск -------------------------------------------------------------

    def run(self) -> SimResult:
        if not self._jobs:
            return self._result()
        # Решение в t=0: S2+ запускает таймеры простоя, даже если первое задание придёт позже
        self._decide(Wake())
        self.env.process(self._arrivals())
        try:
            self.env.run(until=self._done)
        except RuntimeError:
            raise SimulationError(
                f"Тупик: завершено {len(self._results)} из {len(self._jobs)} заданий, "
                f"событий больше нет (в очереди {len(self.queue)}). Проверьте стратегию."
            ) from None
        self._advance()
        return self._result()

    def _result(self) -> SimResult:
        return SimResult(
            strategy=self.scheduler.name,
            seed=self.config.seed,
            pue=self.config.cluster.pue,
            makespan=self._makespan,
            end_time=self._last_t,
            jobs=tuple(sorted(self._results, key=lambda r: r.job_id)),
            energy_by_state_ws=dict(self._by_state),
            energy_by_zone_ws=dict(self._by_zone),
            cost_rub=self._cost,
            co2_kg=sum(self._by_zone.values())
            * self.config.cluster.pue
            / WS_PER_KWH
            * self.tariff.co2_kg_per_kwh,
            power_series=tuple(self._series),
            busy_core_s=self._busy_core_s,
            on_core_s=self._on_core_s,
            boots=self._boots,
            shutdowns=self._shutdowns,
        )


def simulate(config: SimConfig, jobs: Sequence[JobSpec], scheduler: Scheduler) -> SimResult:
    return Simulation(config, jobs, scheduler).run()
