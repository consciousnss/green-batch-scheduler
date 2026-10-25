"""Общие фикстуры сценариев для тестов симулятора."""

from app.scheduling.params import StrategyParams
from app.scheduling.registry import build_scheduler
from app.simulator.engine import simulate
from app.simulator.model import ClusterConfig, JobSpec, NodeProfileSpec, SimConfig
from app.simulator.result import SimResult
from app.simulator.tariff import TariffModel, TariffZone

#: Профиль эталонных сценариев: числа выбраны для удобства ручного счёта, а не из измерений
PROFILE = NodeProfileSpec(
    name="ref",
    cores=4,
    p_idle_w=100.0,
    p_max_w=300.0,
    p_off_w=10.0,
    p_boot_w=200.0,
    boot_s=100.0,
    shutdown_s=50.0,
)


def tariff(offset_s: float = 0.0) -> TariffModel:
    """Ночь 0–1 ч по 2 руб/кВт·ч, день 1–24 ч по 5 руб/кВт·ч; 0,5 кг CO2/кВт·ч."""
    return TariffModel(
        [TariffZone("ночь", 0, 1, 2.0), TariffZone("день", 1, 24, 5.0)],
        co2_kg_per_kwh=0.5,
        offset_s=offset_s,
    )


def config(
    nodes: int = 2,
    pue: float = 1.5,
    initial_on: int | None = None,
    horizon: float | None = None,
) -> SimConfig:
    return SimConfig(
        cluster=ClusterConfig(groups=((PROFILE, nodes),), pue=pue),
        tariff=tariff(),
        initial_on=initial_on,
        horizon=horizon,
    )


def run(
    code: str,
    jobs: list[JobSpec],
    nodes: int = 2,
    params: StrategyParams | None = None,
    initial_on: int | None = None,
    horizon: float | None = None,
) -> SimResult:
    cfg = config(nodes, initial_on=initial_on, horizon=horizon)
    return simulate(cfg, jobs, build_scheduler(code, params))


def job(
    job_id: int,
    submit: float,
    runtime: float,
    procs: int,
    requested: float | None = None,
    *,
    deadline: float | None = None,
    deferrable: bool = False,
) -> JobSpec:
    return JobSpec(
        id=job_id,
        submit=submit,
        runtime=runtime,
        procs=procs,
        requested=requested if requested is not None else runtime,
        deadline=deadline,
        deferrable=deferrable,
    )
