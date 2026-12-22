"""Эксперименты: создание, сборка входа симулятора из БД, сохранение результатов."""

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import asdict
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.models import Job, NodeProfile, Tariff, Trace
from app.core.clock import Clock, SystemClock
from app.core.errors import NotFound, ValidationFailed
from app.costs import service as costs_service
from app.experiments.models import Experiment, PowerPoint, Run, RunMetric
from app.experiments.runner import DataContext, ExperimentOutcome, downsample_power, run_experiment
from app.experiments.schemas import ExperimentIn
from app.experiments.sensitivity import SensitivityReport, run_sensitivity
from app.redundancy import service as redundancy_service
from app.scheduling.params import StrategyParams
from app.simulator.model import ClusterConfig, JobSpec, NodeProfileSpec, SimConfig
from app.simulator.tariff import TariffModel, TariffZone
from app.toxicity.defaults import W_COMPUTE, W_DATA
from app.toxicity.metrics import MetricDef
from app.toxicity.models import Recommendation
from app.toxicity.service import load_definitions

FORM_FIELDS = (
    "name",
    "trace_id",
    "node_profile_id",
    "tariff_id",
    "node_count",
    "pue",
    "seed",
    "jobs_limit",
    "idle_timeout_s",
    "min_on",
)


def parse_form(raw: dict[str, Any], strategies: list[str]) -> ExperimentIn:
    """Пустые необязательные поля отбрасываются; ошибки собираются в одно сообщение."""
    data: dict[str, Any] = {k: v for k, v in raw.items() if k in FORM_FIELDS and v != ""}
    data["strategies"] = strategies
    try:
        return ExperimentIn.model_validate(data)
    except ValidationError as exc:
        parts = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]
        raise ValidationFailed("Проверьте форму — " + "; ".join(parts)) from None


async def create_experiment(
    session: AsyncSession, form: ExperimentIn, actor_id: int | None
) -> Experiment:
    trace = await session.get(Trace, form.trace_id)
    if trace is None or not trace.jobs_count:
        raise ValidationFailed("Трасса не найдена или в ней нет заданий.")
    if await session.get(NodeProfile, form.node_profile_id) is None:
        raise ValidationFailed("Профиль узла не найден.")
    if await session.get(Tariff, form.tariff_id) is None:
        raise ValidationFailed("Тариф не найден.")
    definitions = await load_definitions(session)
    if not definitions:
        raise ValidationFailed("Справочник метрик пуст: выполните `make seed`.")
    experiment = Experiment(
        name=form.name,
        trace_id=form.trace_id,
        node_profile_id=form.node_profile_id,
        tariff_id=form.tariff_id,
        node_count=form.node_count,
        pue=form.pue,
        seed=form.seed,
        jobs_limit=form.jobs_limit,
        strategies=form.strategies,
        params={"idle_timeout_s": form.idle_timeout_s, "min_on": form.min_on},
        metric_snapshot=[asdict(d) for d in definitions],
        created_by=actor_id,
    )
    session.add(experiment)
    await session.flush()
    return experiment


async def get_experiment(session: AsyncSession, experiment_id: int) -> Experiment:
    experiment = await session.get(Experiment, experiment_id)
    if experiment is None:
        raise NotFound("Эксперимент не найден.")
    return experiment


def to_tariff(tariff: Tariff) -> TariffModel:
    zones = [
        TariffZone(z["name"], int(z["start_hour"]), int(z["end_hour"]), float(z["rub_per_kwh"]))
        for z in tariff.zones
    ]
    return TariffModel(zones, tariff.co2_kg_per_kwh)


def to_profile(profile: NodeProfile) -> NodeProfileSpec:
    return NodeProfileSpec(
        profile.name,
        profile.cores,
        profile.p_idle_w,
        profile.p_max_w,
        profile.p_off_w,
        profile.p_boot_w,
        profile.boot_s,
        profile.shutdown_s,
    )


async def load_jobs(session: AsyncSession, trace_id: int, limit: int | None) -> list[JobSpec]:
    """Задания трассы по времени поступления; время сдвигается к нулю (первое поступление = 0)."""
    query = select(Job).where(Job.trace_id == trace_id).order_by(Job.submit_ts, Job.id)
    if limit:
        query = query.limit(limit)
    rows = (await session.scalars(query)).all()
    if not rows:
        raise ValidationFailed("В трассе нет заданий.")
    t0 = rows[0].submit_ts
    return [
        JobSpec(
            id=r.id,
            submit=r.submit_ts - t0,
            runtime=r.runtime_s,
            procs=r.procs,
            requested=max(r.requested_time_s, r.runtime_s),
            deadline=None if r.deadline_ts is None else r.deadline_ts - t0,
            deferrable=r.deferrable,
            command_hash=r.command_hash,
        )
        for r in rows
    ]


def definitions_from_snapshot(experiment: Experiment) -> list[MetricDef]:
    return [MetricDef(**d) for d in experiment.metric_snapshot]


async def build_inputs(
    session: AsyncSession, experiment: Experiment
) -> tuple[SimConfig, list[JobSpec], StrategyParams]:
    profile = await session.get(NodeProfile, experiment.node_profile_id)
    tariff = await session.get(Tariff, experiment.tariff_id)
    if profile is None or tariff is None:
        raise ValidationFailed("Профиль узла или тариф были удалены.")
    config = SimConfig(
        cluster=ClusterConfig(
            groups=((to_profile(profile), experiment.node_count),), pue=experiment.pue
        ),
        tariff=to_tariff(tariff),
        seed=experiment.seed,
    )
    jobs = await load_jobs(session, experiment.trace_id, experiment.jobs_limit)
    params = StrategyParams(
        idle_timeout_s=float(experiment.params["idle_timeout_s"]),
        min_on=int(experiment.params["min_on"]),
    )
    return config, jobs, params


async def save_outcome(
    session: AsyncSession, experiment: Experiment, outcome: ExperimentOutcome, clock: Clock
) -> None:
    now = clock.now()
    for o in outcome.outcomes:
        r = o.result
        run = Run(
            experiment_id=experiment.id,
            strategy=o.code,
            status="done",
            started_at=now,
            finished_at=now,
            toxicity=o.combined.toxicity,
            index=o.combined.index,
            category=o.combined.category,
            details={
                "tox_compute": o.combined.tox_compute,
                "tox_data": o.combined.tox_data,
                "w_compute": o.combined.w_compute,
                "w_data": o.combined.w_data,
                "tox_by_metric": o.index.tox_by_metric,
                "weights": o.index.weights,
                "skipped": list(o.index.skipped),
                "energy_by_state_ws": r.energy_by_state_ws,
                "energy_by_zone_ws": r.energy_by_zone_ws,
                "energy_kwh": r.energy_kwh,
                "makespan_s": r.makespan,
                "end_time_s": r.end_time,
                "boots": r.boots,
                "shutdowns": r.shutdowns,
                "jobs": len(r.jobs),
            },
        )
        session.add(run)
        await session.flush()
        session.add_all(RunMetric(run_id=run.id, metric=k, value=v) for k, v in o.metrics.items())
        points = downsample_power(r.power_series, r.end_time)
        # мощность на объекте: ИТ · PUE (как и энергия в метриках)
        session.add_all(PowerPoint(run_id=run.id, ts=t, power_w=p * r.pue) for t, p in points)
    for rec in outcome.recommendations:
        session.add(
            Recommendation(
                experiment_id=experiment.id,
                kind=rec.kind,
                from_code=rec.from_code,
                to_code=rec.to_code,
                text=rec.text,
                delta_kwh_year=rec.delta_kwh_year,
                delta_rub_year=rec.delta_rub_year,
                delta_co2_year=rec.delta_co2_year,
                delta_deadline_miss=rec.delta_deadline_miss,
                delta_wait_h=rec.delta_wait_h,
                delta_gb=rec.delta_gb,
                index_before=rec.index_before,
                index_after=rec.index_after,
                inputs=rec.inputs,
            )
        )
    experiment.horizon_s = outcome.horizon_s
    experiment.status = "done"
    experiment.message = None
    experiment.finished_at = now


async def _data_inputs(
    session: AsyncSession, experiment: Experiment, clock: Clock
) -> tuple[DataContext | None, frozenset[int] | None]:
    """Снимок состояния данных (группа B), удельные показатели хранения и повторы трассы."""
    report = await redundancy_service.build_report(session, clock)
    repeat_ids = await redundancy_service.trace_repeat_ids(session, experiment.trace_id)
    if not report.dataset_count:
        experiment.data_stats = None
        return None, repeat_ids
    stats = report.data_stats()
    experiment.data_stats = stats.to_json()
    try:
        rates = await costs_service.load_rates(session)
    except ValidationFailed:
        rates = None
    return DataContext(stats, rates), repeat_ids


async def execute(
    session: AsyncSession,
    experiment_id: int,
    progress: Callable[[str, int, int | None, str], Coroutine[Any, Any, None]],
    clock: Clock | None = None,
) -> None:
    """Выполняет эксперимент; ошибки домена сохраняются в статусе, чужие — пробрасываются."""
    clock = clock or SystemClock()
    experiment = await get_experiment(session, experiment_id)
    experiment.status = "running"
    experiment.message = None
    await session.commit()
    loop = asyncio.get_running_loop()
    try:
        config, jobs, params = await build_inputs(session, experiment)
        data, repeat_ids = await _data_inputs(session, experiment, clock)
        await session.commit()
        await progress("running", 0, 2 * len(experiment.strategies), "Подготовка данных")

        def report(done: int, total: int, message: str) -> None:
            asyncio.run_coroutine_threadsafe(progress("running", done, total, message), loop)

        outcome = await asyncio.to_thread(
            run_experiment,
            config,
            jobs,
            experiment.strategies,
            params,
            definitions_from_snapshot(experiment),
            report,
            data,
            repeat_ids,
        )
        await save_outcome(session, experiment, outcome, clock)
        await session.commit()
        await progress("done", 1, 1, "Эксперимент завершён")
    except Exception as exc:
        await session.rollback()
        experiment = await get_experiment(session, experiment_id)
        message = getattr(exc, "message", None)
        experiment.status = "failed"
        experiment.message = message or "Внутренняя ошибка при выполнении эксперимента."
        experiment.finished_at = clock.now()
        await session.commit()
        await progress("failed", 0, None, experiment.message)
        if message is None:
            raise


async def count_jobs(session: AsyncSession, trace_id: int) -> int:
    return int(
        await session.scalar(select(func.count()).select_from(Job).where(Job.trace_id == trace_id))
        or 0
    )


def _lower_is_better(definition: MetricDef) -> bool:
    return definition.x_good < definition.x_bad


async def load_comparison(session: AsyncSession, experiment: Experiment) -> dict[str, Any]:
    """Данные страницы сравнения: таблица метрик, индекс, рекомендации, наборы для графиков."""
    runs = (
        await session.scalars(
            select(Run).where(Run.experiment_id == experiment.id).order_by(Run.id)
        )
    ).all()
    codes = [r.strategy for r in runs]
    values: dict[str, dict[str, float]] = {c: {} for c in codes}
    power: dict[str, list[list[float]]] = {}
    for run in runs:
        for m in await session.scalars(select(RunMetric).where(RunMetric.run_id == run.id)):
            values[run.strategy][m.metric] = m.value
        points = await session.scalars(
            select(PowerPoint).where(PowerPoint.run_id == run.id).order_by(PowerPoint.ts)
        )
        power[run.strategy] = [[round(p.ts / 3600, 4), round(p.power_w / 1000, 4)] for p in points]
    rows = []
    for d in definitions_from_snapshot(experiment):
        row_values = {c: values[c].get(d.code) for c in codes}
        present = {c: v for c, v in row_values.items() if v is not None}
        lower = _lower_is_better(d)
        best = (min if lower else max)(present, key=lambda c: present[c]) if present else None
        rows.append({"def": d, "by_strategy": row_values, "best": best, "lower": lower})
    recs = (
        await session.scalars(
            select(Recommendation)
            .where(Recommendation.experiment_id == experiment.id)
            .order_by(Recommendation.id)
        )
    ).all()
    states = {}
    zones = {}
    for run in runs:
        details = run.details
        states[run.strategy] = {
            k: v / 3_600_000 * experiment.pue for k, v in details["energy_by_state_ws"].items()
        }
        zones[run.strategy] = {
            k: v / 3_600_000 * experiment.pue for k, v in details["energy_by_zone_ws"].items()
        }
    best_index = max(runs, key=lambda r: r.index or 0).strategy if runs else None
    return {
        "runs": runs,
        "codes": codes,
        "rows": rows,
        "recommendations": recs,
        "best_index": best_index,
        "chart": {
            "codes": codes,
            "power": power,
            "states": states,
            "zones": zones,
            "index": {r.strategy: round(r.index or 0, 4) for r in runs},
        },
    }


async def load_run_values(
    session: AsyncSession, experiment: Experiment
) -> dict[str, dict[str, float]]:
    """Значения всех метрик по стратегиям эксперимента: {стратегия: {метрика: значение}}."""
    runs = (
        await session.scalars(
            select(Run).where(Run.experiment_id == experiment.id).order_by(Run.id)
        )
    ).all()
    values: dict[str, dict[str, float]] = {}
    for run in runs:
        rows = await session.scalars(select(RunMetric).where(RunMetric.run_id == run.id))
        values[run.strategy] = {m.metric: m.value for m in rows}
    return values


async def load_sensitivity(
    session: AsyncSession, experiment: Experiment
) -> SensitivityReport | None:
    """Анализ чувствительности по сохранённым метрикам; None — прогонов меньше двух."""
    values = await load_run_values(session, experiment)
    if len(values) < 2:
        return None
    first = await session.scalar(
        select(Run).where(Run.experiment_id == experiment.id).order_by(Run.id).limit(1)
    )
    assert first is not None
    baseline = "S0" if "S0" in values else next(iter(values))
    return run_sensitivity(
        values,
        baseline,
        definitions_from_snapshot(experiment),
        w_compute=float(first.details.get("w_compute", W_COMPUTE)),
        w_data=float(first.details.get("w_data", W_DATA)),
        seed=experiment.seed,
    )
