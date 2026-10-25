"""Проверки движка: валидация входа, ошибочные действия планировщика, тарифы, мощность."""

import pytest

from app.core.errors import AppError
from app.simulator.api import (
    Action,
    ClusterState,
    Hold,
    PowerOff,
    PowerOn,
    SimEvent,
    Start,
)
from app.simulator.engine import simulate
from app.simulator.errors import SimulationError
from app.simulator.model import ClusterConfig, NodeProfileSpec, NodeState, SimConfig
from app.simulator.power import node_power, state_category
from app.simulator.tariff import TariffModel, TariffZone
from app.simulator.workload import generate_poisson_jobs
from tests.simulator.scenarios import PROFILE, config, job, run, tariff


class Scripted:
    """Планировщик, возвращающий заранее заданные действия на первое событие."""

    name = "scripted"

    def __init__(self, actions: list[Action]) -> None:
        self._actions = actions

    def on_event(self, state: ClusterState, event: SimEvent) -> list[Action]:
        if not state.queue:  # первое решение в t=0 приходит до поступления заданий
            return []
        actions, self._actions = self._actions, []
        return actions


class Idle:
    name = "idle"

    def on_event(self, state: ClusterState, event: SimEvent) -> list[Action]:
        return []


def _sim(actions: list[Action]) -> None:
    simulate(config(), [job(1, 0, 100, 2)], Scripted(actions))


def test_simulation_error_is_an_app_error() -> None:
    assert issubclass(SimulationError, AppError)


def test_job_larger_than_cluster_is_rejected() -> None:
    with pytest.raises(SimulationError, match="ядер"):
        run("S0", [job(1, 0, 10, 9)])


def test_duplicate_job_ids_are_rejected() -> None:
    with pytest.raises(SimulationError, match="уникальны"):
        run("S0", [job(1, 0, 10, 1), job(1, 5, 10, 1)])


@pytest.mark.parametrize(
    "bad",
    [
        lambda: job(1, -1, 10, 1),
        lambda: job(1, 0, 0, 1),
        lambda: job(1, 0, 10, 0),
    ],
)
def test_invalid_job_parameters(bad: object) -> None:
    with pytest.raises(SimulationError):
        bad()  # type: ignore[operator]


def test_invalid_profile_and_cluster() -> None:
    with pytest.raises(SimulationError):
        NodeProfileSpec("x", 0, 100, 300, 10, 200, 1, 1)
    with pytest.raises(SimulationError):
        NodeProfileSpec("x", 4, 400, 300, 10, 200, 1, 1)
    with pytest.raises(SimulationError):
        ClusterConfig(groups=((PROFILE, 1),), pue=0.9)
    with pytest.raises(SimulationError):
        ClusterConfig(groups=(), pue=1.2)


def test_initial_on_out_of_range() -> None:
    with pytest.raises(SimulationError, match="initial_on"):
        run("S0", [job(1, 0, 10, 1)], initial_on=5)


def test_start_of_unknown_job_is_rejected() -> None:
    with pytest.raises(SimulationError, match="нет в очереди"):
        _sim([Start(99, ((0, 2),))])


def test_start_with_wrong_core_count_is_rejected() -> None:
    with pytest.raises(SimulationError, match="не то число ядер"):
        _sim([Start(1, ((0, 1),))])


def test_start_beyond_free_cores_is_rejected() -> None:
    with pytest.raises(SimulationError):
        simulate(config(), [job(1, 0, 100, 6)], Scripted([Start(1, ((0, 6),))]))


def test_start_of_held_job_is_rejected() -> None:
    with pytest.raises(SimulationError, match="удерживаемого"):
        _sim([Hold(1, 500.0), Start(1, ((0, 2),))])


def test_power_on_of_running_node_is_rejected() -> None:
    with pytest.raises(SimulationError, match="Включение"):
        _sim([PowerOn(0)])


def test_power_off_of_busy_node_is_rejected() -> None:
    with pytest.raises(SimulationError):
        _sim([Start(1, ((0, 2),)), PowerOff(0)])


def test_idle_scheduler_ends_in_deadlock_error() -> None:
    with pytest.raises(SimulationError, match="Тупик"):
        simulate(config(), [job(1, 0, 100, 2)], Idle())


def test_power_model_by_state() -> None:
    assert node_power(PROFILE, NodeState.OFF, 0) == 10
    assert node_power(PROFILE, NodeState.BOOTING, 0) == 200
    assert node_power(PROFILE, NodeState.SHUTTING_DOWN, 0) == 200
    assert node_power(PROFILE, NodeState.IDLE, 0) == 100
    assert node_power(PROFILE, NodeState.BUSY, 2) == 200
    assert node_power(PROFILE, NodeState.BUSY, 4) == 300
    assert state_category(NodeState.OFF) == "off"
    assert state_category(NodeState.IDLE) == "idle"
    assert state_category(NodeState.BUSY) == "busy"


def test_tariff_validation() -> None:
    with pytest.raises(SimulationError):
        TariffModel([TariffZone("a", 0, 10, 1.0)], 0.1)  # не покрывает сутки
    with pytest.raises(SimulationError):
        TariffModel([TariffZone("a", 1, 24, 1.0)], 0.1)  # не с нуля
    with pytest.raises(SimulationError):
        TariffModel([TariffZone("a", 0, 24, -1.0)], 0.1)
    with pytest.raises(SimulationError):
        TariffModel([TariffZone("a", 0, 24, 1.0)], -0.1)


def test_tariff_segments_split_at_zone_boundaries() -> None:
    t = tariff()
    parts = [(z.name, d) for z, d in t.segments(3000, 90_000)]
    assert parts == [("ночь", 600), ("день", 82_800), ("ночь", 3600)]
    assert sum(d for _, d in parts) == 87_000
    assert t.next_boundary(0) == 3600 and t.next_boundary(3600) == 86_400
    assert t.min_price == 2.0


def test_tariff_offset_shifts_the_day() -> None:
    t = tariff(offset_s=3000)  # t=0 симуляции — 00:50
    assert t.zone_at(0).name == "ночь"
    assert t.zone_at(700).name == "день"
    assert t.next_boundary(0) == 600


def test_runs_are_deterministic() -> None:
    jobs = generate_poisson_jobs(40, seed=3, mean_interarrival_s=120, max_procs=8)
    for code in ("S0", "S1", "S2", "S3", "S4"):
        assert run(code, jobs, nodes=4) == run(code, jobs, nodes=4)


def test_workload_generator_is_seeded_and_valid() -> None:
    a = generate_poisson_jobs(50, seed=1, mean_interarrival_s=60, max_procs=8)
    b = generate_poisson_jobs(50, seed=1, mean_interarrival_s=60, max_procs=8)
    c = generate_poisson_jobs(50, seed=2, mean_interarrival_s=60, max_procs=8)
    assert a == b and a != c
    assert [j.submit for j in a] == sorted(j.submit for j in a)
    assert all(1 <= j.procs <= 8 and j.requested >= 1 for j in a)
    assert all(j.deadline is not None and j.deadline > j.submit for j in a)


def test_config_helper_defaults() -> None:
    cfg: SimConfig = config(nodes=3)
    assert cfg.cluster.pue == 1.5 and cfg.horizon is None
