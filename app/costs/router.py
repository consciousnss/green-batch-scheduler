from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from app.auth.deps import SessionDep, require_role
from app.auth.models import Role, User
from app.core.errors import ValidationFailed
from app.costs import service
from app.costs.model import cost_report
from app.redundancy import service as redundancy
from app.web.templating import templates

router = APIRouter(prefix="/costs")

Viewer = Annotated[User, Depends(require_role(Role.PLANNER, Role.ADMIN, Role.AUDITOR))]


@router.get("", response_class=HTMLResponse)
async def costs_page(request: Request, session: SessionDep, user: Viewer) -> Response:
    try:
        profile = await service.load_profile(session)
        rates = await service.load_rates(session)
    except ValidationFailed as exc:
        return templates.TemplateResponse(request, "costs/index.html", {"missing": str(exc)})
    report = await redundancy.build_report(session)
    costs = cost_report(rates, report.total_bytes, report.redundant_bytes, report.dark_bytes)
    context = {
        "profile": profile,
        "costs": costs,
        "report": report,
        "by_category": await service.breakdown(session, "category", rates),
        "by_owner": await service.breakdown(session, "owner", rates),
    }
    return templates.TemplateResponse(request, "costs/index.html", context)
