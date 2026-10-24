from collections.abc import Sequence
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.audit import service
from app.audit.models import AccessLog, ChangeLog
from app.auth import service as auth_service
from app.auth.deps import SessionDep, require_role
from app.auth.models import Role, User
from app.web.templating import templates

router = APIRouter()

ReaderDep = Annotated[User, Depends(require_role(Role.ADMIN, Role.AUDITOR))]


@router.get("/audit", response_class=HTMLResponse)
async def audit_page(
    request: Request,
    session: SessionDep,
    reader: ReaderDep,
    tab: Literal["changes", "access"] = "changes",
    page: int = 1,
) -> HTMLResponse:
    rows: Sequence[ChangeLog | AccessLog]
    if tab == "changes":
        rows, total = await service.list_changes(session, page)
    else:
        rows, total = await service.list_access(session, page)
    logins = await auth_service.get_logins(session, {r.user_id for r in rows if r.user_id})
    pages = max((total + service.PAGE_SIZE - 1) // service.PAGE_SIZE, 1)
    return templates.TemplateResponse(
        request,
        "audit/index.html",
        {"tab": tab, "rows": rows, "logins": logins, "page": max(page, 1), "pages": pages},
    )
