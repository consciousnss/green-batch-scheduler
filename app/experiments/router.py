from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from redis.asyncio import Redis
from sqlalchemy import select

from app.auth.deps import SessionDep, require_role
from app.auth.models import Role, User
from app.catalog.models import NodeProfile, Tariff, Trace
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.redis import get_redis
from app.experiments import exports, service
from app.experiments.models import Experiment
from app.experiments.tasks import lock_key, progress_key, run_experiment_task
from app.inventory.progress import read_progress
from app.reports import export as reports_export
from app.scheduling.registry import STRATEGIES
from app.web.templating import flash, templates

router = APIRouter(prefix="/experiments")

Viewer = Annotated[User, Depends(require_role(Role.PLANNER, Role.ADMIN, Role.AUDITOR))]
Planner = Annotated[User, Depends(require_role(Role.PLANNER))]
RedisDep = Annotated[Redis, Depends(get_redis)]

STRATEGY_TITLES = {
    "S0": "FIFO, все узлы включены",
    "S1": "EASY backfilling",
    "S2": "S1 + выключение простаивающих",
    "S3": "S2 + консолидация",
    "S4": "S3 + сдвиг во времени",
}


async def _form_page(
    request: Request,
    session: SessionDep,
    values: dict[str, Any],
    chosen: list[str],
    error: str | None = None,
) -> Response:
    context = {
        "values": values,
        "chosen": chosen,
        "traces": (await session.scalars(select(Trace).order_by(Trace.id))).all(),
        "profiles": (await session.scalars(select(NodeProfile).order_by(NodeProfile.name))).all(),
        "tariffs": (await session.scalars(select(Tariff).order_by(Tariff.name))).all(),
        "strategy_titles": STRATEGY_TITLES,
        "error": error,
    }
    return templates.TemplateResponse(
        request, "experiments/form.html", context, status_code=422 if error else 200
    )


@router.get("", response_class=HTMLResponse)
async def experiment_list(request: Request, session: SessionDep, user: Viewer) -> Response:
    items = (
        await session.scalars(select(Experiment).order_by(Experiment.id.desc()).limit(200))
    ).all()
    return templates.TemplateResponse(
        request, "experiments/list.html", {"items": items, "can_run": user.role == Role.PLANNER}
    )


@router.get("/new", response_class=HTMLResponse)
async def experiment_new(
    request: Request, session: SessionDep, user: Planner, copy_of: int | None = None
) -> Response:
    values: dict[str, Any] = {
        "node_count": 8,
        "pue": 1.4,
        "seed": 42,
        "idle_timeout_s": 600,
        "min_on": 1,
    }
    chosen = list(STRATEGIES)
    if copy_of is not None:
        source = await service.get_experiment(session, copy_of)
        values.update(
            name=f"{source.name} (повтор)",
            trace_id=source.trace_id,
            node_profile_id=source.node_profile_id,
            tariff_id=source.tariff_id,
            node_count=source.node_count,
            pue=source.pue,
            seed=source.seed,
            jobs_limit=source.jobs_limit or "",
            **source.params,
        )
        chosen = list(source.strategies)
    return await _form_page(request, session, values, chosen)


@router.post("")
async def experiment_create(
    request: Request, session: SessionDep, redis: RedisDep, user: Planner
) -> Response:
    raw = await request.form()
    form = {k: str(v) for k, v in raw.items() if k != "csrf_token"}
    chosen = [str(v) for v in raw.getlist("strategies")]
    try:
        parsed = service.parse_form(form, chosen)
        experiment = await service.create_experiment(session, parsed, user.id)
    except (ValidationFailed, AppError) as exc:
        return await _form_page(request, session, form, chosen, exc.message)
    await session.commit()
    if not await redis.set(lock_key(experiment.id), "1", nx=True, ex=7200):
        raise Conflict("Этот эксперимент уже выполняется.")
    try:
        task = run_experiment_task.delay(experiment.id, user.id)
    except Exception:
        await redis.delete(lock_key(experiment.id))
        experiment.status = "failed"
        experiment.message = "Очередь задач недоступна."
        await session.commit()
        raise AppError("Не удалось запустить эксперимент: очередь задач недоступна.") from None
    experiment.task_id = str(task.id)
    await session.commit()
    flash(request, f"Эксперимент «{experiment.name}» запущен.")
    return RedirectResponse(f"/experiments/{experiment.id}", status_code=303)


@router.get("/{experiment_id:int}", response_class=HTMLResponse)
async def experiment_detail(
    request: Request, experiment_id: int, session: SessionDep, redis: RedisDep, user: Viewer
) -> Response:
    experiment = await service.get_experiment(session, experiment_id)
    context: dict[str, Any] = {
        "experiment": experiment,
        "can_run": user.role == Role.PLANNER,
        "strategy_titles": STRATEGY_TITLES,
    }
    if experiment.status == "done":
        context.update(await service.load_comparison(session, experiment))
        context["sensitivity"] = await service.load_sensitivity(session, experiment)
        return templates.TemplateResponse(request, "experiments/detail.html", context)
    context["progress"] = await read_progress(
        redis, str(experiment.id), progress_key(experiment.id)
    )
    return templates.TemplateResponse(request, "experiments/running.html", context)


@router.get("/{experiment_id:int}/progress", response_class=HTMLResponse)
async def experiment_progress(
    request: Request, experiment_id: int, session: SessionDep, redis: RedisDep, user: Viewer
) -> Response:
    """Фрагмент прогресса; по завершении просит HTMX перезагрузить страницу целиком."""
    experiment = await service.get_experiment(session, experiment_id)
    progress = await read_progress(redis, str(experiment.id), progress_key(experiment.id))
    response = templates.TemplateResponse(
        request,
        "experiments/progress.html",
        {"experiment": experiment, "progress": progress},
    )
    if experiment.status in ("done", "failed"):
        response.headers["HX-Refresh"] = "true"
    return response


EXPORT_KINDS = {
    "runs": "итоги по стратегиям",
    "metrics": "значения метрик",
    "sensitivity": "анализ чувствительности",
}


@router.get("/{experiment_id:int}/export/{kind}.csv")
async def experiment_export(
    experiment_id: int, kind: str, session: SessionDep, user: Viewer
) -> Response:
    experiment = await service.get_experiment(session, experiment_id)
    if experiment.status != "done":
        raise Conflict("Выгрузка доступна после завершения эксперимента.")
    if kind not in EXPORT_KINDS:
        raise NotFound("Такой выгрузки нет.")
    if kind == "runs":
        comparison = await service.load_comparison(session, experiment)
        table = exports.runs_table(comparison["runs"])
    elif kind == "metrics":
        values = await service.load_run_values(session, experiment)
        table = exports.metrics_table(values, service.definitions_from_snapshot(experiment))
    else:
        report = await service.load_sensitivity(session, experiment)
        if report is None:
            raise Conflict("Для анализа чувствительности нужно не менее двух стратегий.")
        table = exports.sensitivity_table(report)
    return Response(
        reports_export.to_csv(table.headers, table.rows),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="experiment-{experiment_id}-{kind}.csv"'
        },
    )
