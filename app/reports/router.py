import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from redis.asyncio import Redis

from app.auth.deps import CurrentUser, SessionDep, require_role
from app.auth.models import Role, User
from app.core.clock import SystemClock
from app.core.errors import NotFound
from app.core.redis import get_redis
from app.reports import export, snapshots, stats, tables
from app.web.templating import flash, templates

router = APIRouter()

CACHE_TTL_S = 60
CACHE_PREFIX = "dash:summary:"

Planner = Annotated[User, Depends(require_role(Role.PLANNER, Role.ADMIN))]
RedisDep = Annotated[Redis, Depends(get_redis)]

#: графики динамики: (заголовок, коды рядов)
TREND_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Индексы и токсичность данных", ("index_data", "tox_data", "best_index")),
    (
        "Доли избыточных данных",
        ("d_dup_share", "d_version_share", "d_dark_share", "d_nometa_share", "d_anomaly_share"),
    ),
    ("Объекты каталога", ("datasets", "jobs", "experiments")),
)


async def cached_summary(session: SessionDep, redis: Redis, user: User) -> dict[str, Any]:
    owner = user if user.role is Role.OWNER else None
    key = f"{CACHE_PREFIX}{'owner:' + str(user.id) if owner else 'all'}"
    raw = await redis.get(key)
    if raw:
        return json.loads(raw)  # type: ignore[no-any-return]
    summary = await stats.build_summary(session, owner=owner)
    await redis.set(key, json.dumps(summary), ex=CACHE_TTL_S)
    return summary


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request, session: SessionDep, redis: RedisDep, user: CurrentUser
) -> Response:
    summary = await cached_summary(session, redis, user)
    trends: list[dict[str, Any]] = []
    if user.role is not Role.OWNER:
        codes = [c for _, group in TREND_GROUPS for c in group]
        series = await snapshots.load_series(session, codes)
        for title, group in TREND_GROUPS:
            lines = [
                {
                    "name": snapshots.LABELS[c],
                    "points": [[ts.isoformat(), v] for ts, v in series[c]],
                }
                for c in group
                if c in series
            ]
            if lines:
                trends.append({"title": title, "series": lines})
    context = {
        "summary": summary,
        "trends": trends,
        "can_snapshot": user.role in (Role.PLANNER, Role.ADMIN),
    }
    return templates.TemplateResponse(request, "reports/dashboard.html", context)


Auditor = Annotated[User, Depends(require_role(Role.ADMIN, Role.AUDITOR))]

REPORT_LINKS: tuple[tuple[str, str, str], ...] = (
    (
        "datasets",
        "Инвентаризация датасетов",
        "Полный перечень датасетов с владельцами, датами и хешами.",
    ),
    ("changes", "Журнал изменений", "Кто, когда и что менял (последние 50 000 записей)."),
    ("access", "Журнал доступа", "Обращения к маршрутам системы (последние 50 000 записей)."),
    (
        "experiments",
        "Результаты экспериментов",
        "Индекс, категория, энергия, стоимость и CO₂ по стратегиям.",
    ),
    ("redundancy", "Кандидаты на удаление", "Дубликаты, устаревшие версии и тёмные данные."),
    ("snapshots", "Снимки показателей", "Динамика метрик, записанная по расписанию."),
)


async def _table(kind: str, session: SessionDep) -> tables.Table:
    loader = tables.TABLES.get(kind)
    if loader is None:
        raise NotFound("Такого отчёта нет.")
    return await loader(session)


@router.get("/reports", response_class=HTMLResponse)
async def reports_page(request: Request, user: Auditor) -> Response:
    return templates.TemplateResponse(request, "reports/index.html", {"links": REPORT_LINKS})


@router.get("/reports/{kind}.csv")
async def report_csv(kind: str, session: SessionDep, user: Auditor) -> Response:
    table = await _table(kind, session)
    return Response(
        export.to_csv(table.headers, table.rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{kind}.csv"'},
    )


@router.get("/reports/{kind}/print", response_class=HTMLResponse)
async def report_print(kind: str, request: Request, session: SessionDep, user: Auditor) -> Response:
    table = await _table(kind, session)
    rows = [[export.safe_cell(v) for v in row] for row in table.rows]
    context = {"table": table, "rows": rows, "now": SystemClock().now(), "author": user.login}
    return templates.TemplateResponse(request, "reports/print.html", context)


@router.post("/dashboard/snapshot")
async def make_snapshot(
    request: Request, session: SessionDep, redis: RedisDep, user: Planner
) -> RedirectResponse:
    await snapshots.take_snapshot(session)
    await session.commit()
    for key in await redis.keys(f"{CACHE_PREFIX}*"):
        await redis.delete(key)
    flash(request, "Снимок показателей записан.")
    return RedirectResponse("/", status_code=303)
