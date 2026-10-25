from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth.deps import CurrentUser, SessionDep, require_role
from app.auth.models import Role, User
from app.core.errors import ValidationFailed
from app.lifecycle import service
from app.web.templating import flash, templates

router = APIRouter(prefix="/lifecycle")

Requester = Annotated[User, Depends(require_role(Role.OWNER, Role.PLANNER))]
Planner = Annotated[User, Depends(require_role(Role.PLANNER))]
Approver = Annotated[User, Depends(require_role(Role.PLANNER, Role.ADMIN))]
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]

STATUS_TITLES = {
    "requested": "ожидает подтверждения",
    "approved": "подтверждена",
    "rejected": "отклонена",
    "executed": "исполнена",
    "failed": "сбой",
}


@router.get("", response_class=HTMLResponse)
async def lifecycle_page(request: Request, session: SessionDep, user: CurrentUser) -> Response:
    context = {
        "requests": await service.list_requests(session, user),
        "rules": [] if user.role == Role.OWNER else await service.list_rules(session),
        "status_titles": STATUS_TITLES,
        "actions": service.ACTIONS,
        "can_request": user.role in (Role.OWNER, Role.PLANNER),
        "can_decide": user.role in (Role.PLANNER, Role.ADMIN),
        "can_execute": user.role == Role.ADMIN,
        "can_edit_rules": user.role == Role.PLANNER,
        "show_rules": user.role != Role.OWNER,
    }
    return templates.TemplateResponse(request, "lifecycle/index.html", context)


@router.post("/rules")
async def rule_create(request: Request, session: SessionDep, user: Planner) -> Response:
    form = {k: str(v) for k, v in (await request.form()).items()}
    await service.create_rule(session, form, user)
    await session.commit()
    flash(request, "Правило сохранено.")
    return RedirectResponse("/lifecycle", status_code=303)


@router.post("/rules/{rule_id:int}/delete")
async def rule_delete(
    request: Request, rule_id: int, session: SessionDep, user: Planner
) -> Response:
    await service.delete_rule(session, rule_id)
    await session.commit()
    flash(request, "Правило удалено.")
    return RedirectResponse("/lifecycle", status_code=303)


@router.post("/run")
async def rules_run(request: Request, session: SessionDep, user: Approver) -> Response:
    result = await service.evaluate_rules(session)
    await session.commit()
    flash(
        request,
        f"Правила применены: в архив переведено {result.archived}, создано заявок на удаление "
        f"{result.requested}.",
    )
    return RedirectResponse("/lifecycle", status_code=303)


@router.post("/requests")
async def request_create(request: Request, session: SessionDep, user: Requester) -> Response:
    form = await request.form()
    try:
        dataset_id = int(str(form.get("dataset_id", "")).strip())
    except ValueError:
        raise ValidationFailed("ID датасета должен быть целым числом.") from None
    created = await service.create_request(
        session, user, dataset_id, str(form.get("action", "")), str(form.get("reason", ""))
    )
    await session.commit()
    flash(request, f"Заявка № {created.id} создана и ждёт подтверждения.")
    return RedirectResponse("/lifecycle", status_code=303)


@router.post("/requests/{request_id:int}/approve")
async def request_approve(
    request: Request, request_id: int, session: SessionDep, user: Approver
) -> Response:
    await service.decide(session, user, request_id, True)
    await session.commit()
    flash(request, f"Заявка № {request_id} подтверждена.")
    return RedirectResponse("/lifecycle", status_code=303)


@router.post("/requests/{request_id:int}/reject")
async def request_reject(
    request: Request, request_id: int, session: SessionDep, user: Approver
) -> Response:
    await service.decide(session, user, request_id, False)
    await session.commit()
    flash(request, f"Заявка № {request_id} отклонена.")
    return RedirectResponse("/lifecycle", status_code=303)


@router.post("/requests/{request_id:int}/execute")
async def request_execute(
    request: Request, request_id: int, session: SessionDep, user: Admin
) -> Response:
    done = await service.execute(session, user, request_id)
    await session.commit()
    flash(request, f"Заявка № {request_id} исполнена: «{done.dataset_path}».")
    return RedirectResponse("/lifecycle", status_code=303)
