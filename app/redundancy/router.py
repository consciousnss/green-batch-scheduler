from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from app.auth.deps import SessionDep, require_role
from app.auth.models import Role, User
from app.catalog.models import Trace
from app.core.errors import ValidationFailed
from app.costs import service as costs
from app.costs.model import StorageRates
from app.redundancy import service
from app.web.templating import flash, templates

router = APIRouter(prefix="/redundancy")

Viewer = Annotated[User, Depends(require_role(Role.PLANNER, Role.ADMIN, Role.AUDITOR))]
Planner = Annotated[User, Depends(require_role(Role.PLANNER))]

TABS = (
    ("duplicates", "Дубликаты"),
    ("versions", "Версии"),
    ("dark", "Тёмные данные"),
    ("repeats", "Повторные вычисления"),
    ("quality", "Качество"),
)


@router.get("", response_class=HTMLResponse)
async def redundancy_page(
    request: Request, session: SessionDep, user: Viewer, tab: str = "duplicates"
) -> Response:
    if tab not in dict(TABS):
        tab = "duplicates"
    report = await service.build_report(session)
    rates: StorageRates | None
    try:
        rates = await costs.load_rates(session)
    except ValidationFailed:
        rates = None  # профиль хранения не задан: объёмы покажем без денег
    context = {
        "report": report,
        "rates": rates,
        "tab": tab,
        "tabs": TABS,
        "can_decide": user.role == Role.PLANNER,
        "traces": (await session.scalars(select(Trace).order_by(Trace.id))).all(),
        "compress": await service.sample_compress_ratio(session) if tab == "quality" else None,
    }
    return templates.TemplateResponse(request, "redundancy/index.html", context)


@router.post("/duplicates/{sha256}/decide")
async def decide(
    request: Request,
    sha256: str,
    session: SessionDep,
    user: Planner,
    status: Annotated[str, Form()],
) -> Response:
    await service.decide_duplicates(session, sha256, status, user)
    await session.commit()
    flash(request, "Решение по группе дубликатов сохранено.")
    return RedirectResponse("/redundancy?tab=duplicates", status_code=303)


@router.post("/link-inputs")
async def link_inputs(
    request: Request,
    session: SessionDep,
    user: Planner,
    trace_id: Annotated[int, Form()],
    seed: Annotated[int, Form()] = 42,
    repeat_share: Annotated[float, Form()] = 0.2,
) -> Response:
    linked = await service.link_inputs(session, trace_id, seed, repeat_share)
    await session.commit()
    flash(request, f"Входные датасеты назначены {linked} заданиям (синтетическая привязка).")
    return RedirectResponse("/redundancy?tab=repeats", status_code=303)
