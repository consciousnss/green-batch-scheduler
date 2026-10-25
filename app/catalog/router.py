from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth.deps import CurrentUser, SessionDep
from app.auth.models import Role, User
from app.catalog import service
from app.catalog.query import TableParams
from app.catalog.registry import SPECS, EntitySpec
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.web.templating import flash, templates

router = APIRouter(prefix="/catalog")


def spec_or_404(entity: str) -> EntitySpec:
    spec = SPECS.get(entity)
    if spec is None:
        raise NotFound("Раздел каталога не найден.")
    return spec


def _fields(spec: EntitySpec, user: User) -> list[Any]:
    return [f for f in spec.fields if not (f.staff_only and user.role == Role.OWNER)]


def _form_page(
    request: Request,
    spec: EntitySpec,
    user: User,
    values: dict[str, str],
    *,
    action: str,
    item_id: int | None = None,
    error: str | None = None,
) -> Response:
    return templates.TemplateResponse(
        request,
        "catalog/form.html",
        {
            "spec": spec,
            "fields": _fields(spec, user),
            "values": values,
            "action": action,
            "item_id": item_id,
            "error": error,
        },
        status_code=422 if error else 200,
    )


@router.get("/{entity}", response_class=HTMLResponse)
async def list_view(
    request: Request, entity: str, session: SessionDep, user: CurrentUser
) -> Response:
    spec = spec_or_404(entity)
    if not spec.can_view(user.role):
        raise Forbidden()
    params = TableParams.from_query(request.query_params, [f.name for f in spec.filters])
    page = await service.list_page(session, spec, user, params)
    context = {"spec": spec, "page": page, "can_edit": spec.can_edit(user.role)}
    htmx = request.headers.get("HX-Request") and not request.headers.get(
        "HX-History-Restore-Request"
    )
    return templates.TemplateResponse(
        request, "partials/table.html" if htmx else "catalog/list.html", context
    )


@router.get("/{entity}/new", response_class=HTMLResponse)
async def new_form(request: Request, entity: str, user: CurrentUser) -> Response:
    spec = spec_or_404(entity)
    if not (spec.can_edit(user.role) and spec.schema):
        raise Forbidden()
    return _form_page(request, spec, user, {}, action=f"/catalog/{spec.key}")


@router.post("/{entity}")
async def create(request: Request, entity: str, session: SessionDep, user: CurrentUser) -> Response:
    spec = spec_or_404(entity)
    form = dict(await request.form())
    try:
        obj = await service.create_item(session, spec, user, form)
    except (ValidationFailed, Conflict) as exc:
        return _form_page(
            request,
            spec,
            user,
            {k: str(v) for k, v in form.items()},
            action=f"/catalog/{spec.key}",
            error=exc.message,
        )
    await session.commit()
    flash(request, f"Добавлено: {spec.title_one} #{obj.id}.")
    return RedirectResponse(f"/catalog/{spec.key}", status_code=303)


@router.get("/{entity}/{item_id:int}/edit", response_class=HTMLResponse)
async def edit_form(
    request: Request, entity: str, item_id: int, session: SessionDep, user: CurrentUser
) -> Response:
    spec = spec_or_404(entity)
    obj = await service.get_item(session, spec, user, item_id, write=True)
    if not spec.schema:
        raise Forbidden()
    return _form_page(
        request,
        spec,
        user,
        service.form_values(spec, obj),
        action=f"/catalog/{spec.key}/{item_id}",
        item_id=item_id,
    )


@router.post("/{entity}/{item_id:int}")
async def update(
    request: Request, entity: str, item_id: int, session: SessionDep, user: CurrentUser
) -> Response:
    spec = spec_or_404(entity)
    form = dict(await request.form())
    try:
        await service.update_item(session, spec, user, item_id, form)
    except (ValidationFailed, Conflict) as exc:
        return _form_page(
            request,
            spec,
            user,
            {k: str(v) for k, v in form.items()},
            action=f"/catalog/{spec.key}/{item_id}",
            item_id=item_id,
            error=exc.message,
        )
    await session.commit()
    flash(request, f"Сохранено: {spec.title_one} #{item_id}.")
    return RedirectResponse(f"/catalog/{spec.key}", status_code=303)


@router.post("/{entity}/{item_id:int}/delete")
async def delete(
    request: Request, entity: str, item_id: int, session: SessionDep, user: CurrentUser
) -> Response:
    spec = spec_or_404(entity)
    await service.delete_item(session, spec, user, item_id)
    await session.commit()
    flash(request, f"Удалено: {spec.title_one} #{item_id}.")
    return RedirectResponse(f"/catalog/{spec.key}", status_code=303)
