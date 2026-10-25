"""Результат прогона симуляции."""

from dataclasses import dataclass

WS_PER_KWH = 3_600_000.0


@dataclass(frozen=True, slots=True)
class JobResult:
    job_id: int
    submit: float
    start: float
    end: float
    procs: int
    #: пары (id узла, число ядер)
    allocation: tuple[tuple[int, int], ...]
    #: энергия ИТ-оборудования, приходящаяся на задание (без PUE), Вт·с:
    #: ядра × p_max узла / число ядер узла × время выполнения
    energy_ws: float
    deadline: float | None

    @property
    def nodes(self) -> tuple[int, ...]:
        return tuple(n for n, _ in self.allocation)

    @property
    def wait(self) -> float:
        return self.start - self.submit

    @property
    def deadline_missed(self) -> bool:
        return self.deadline is not None and self.end > self.deadline


@dataclass(frozen=True, slots=True)
class SimResult:
    strategy: str
    seed: int
    pue: float
    #: момент завершения последнего задания
    makespan: float
    #: конец интервала учёта энергии: max(makespan, горизонт из конфигурации)
    end_time: float
    jobs: tuple[JobResult, ...]
    #: энергия ИТ по состояниям узлов (busy/idle/boot/off), Вт·с, без PUE
    energy_by_state_ws: dict[str, float]
    #: энергия ИТ по зонам тарифа, Вт·с, без PUE
    energy_by_zone_ws: dict[str, float]
    cost_rub: float
    co2_kg: float
    #: точки смены суммарной мощности ИТ: (время, Вт) — мощность постоянна до следующей точки
    power_series: tuple[tuple[float, float], ...]
    busy_core_s: float
    on_core_s: float
    boots: int
    shutdowns: int

    @property
    def energy_it_ws(self) -> float:
        return sum(self.energy_by_state_ws.values())

    @property
    def energy_it_kwh(self) -> float:
        return self.energy_it_ws / WS_PER_KWH

    @property
    def energy_kwh(self) -> float:
        """Энергия объекта: E = E_IT · PUE."""
        return self.energy_it_kwh * self.pue

    @property
    def idle_share(self) -> float:
        total = self.energy_it_ws
        return self.energy_by_state_ws["idle"] / total if total else 0.0

    @property
    def utilisation(self) -> float:
        return self.busy_core_s / self.on_core_s if self.on_core_s else 0.0

    @property
    def mean_wait_s(self) -> float:
        return sum(j.wait for j in self.jobs) / len(self.jobs) if self.jobs else 0.0

    @property
    def deadline_miss_share(self) -> float:
        return sum(j.deadline_missed for j in self.jobs) / len(self.jobs) if self.jobs else 0.0
