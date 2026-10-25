from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from redis.asyncio import Redis

from app.auth.deps import SessionDep, require_role
from app.auth.models import Role, User
from app.catalog.models import Trace
from app.catalog.registry import SOURCES
from app.core.crypto import get_crypto
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.redis import get_redis
from app.inventory import service
from app.inventory.progress import lock_key, read_progress
from app.inventory.tasks import scan_source_task
from app.web.templating import flash, templates

router = APIRouter(prefix="/catalog")

SourceEditor = Annotated[User, Depends(require_role(Role.PLANNER, Role.ADMIN))]
TraceEditor = Annotated[User, Depends(require_role(Role.PLANNER))]
RedisDep = Annotated[Redis, Depends(get_redis)]

SOURCE_FIELDS = ("name", "kind", "fs_path", "s3_endpoint", "s3_bucket", "s3_prefix")


def _source_form(
    request: Request,
    values: dict[str, str],
    *,
    action: str,
    editing: bool,
    error: str | None = None,
) -> Response:
    return templates.TemplateResponse(
        request,
        "inventory/source_form.html",
        {"values": values, "action": action, "editing": editing, "error": error},
        status_code=422 if error else 200,
    )


@router.get("/sources/new", response_class=HTMLResponse)
async def source_new(request: Request, user: SourceEditor) -> Response:
    return _source_form(request, {"kind": "fs"}, action="/catalog/sources", editing=False)


@router.post("/sources")
async def source_create(request: Request, session: SessionDep, user: SourceEditor) -> Response:
    form = {k: str(v) for k, v in (await request.form()).items()}
    try:
        source = await service.save_source(session, form)
    except (ValidationFailed, Conflict) as exc:
        shown = {k: v for k, v in form.items() if k in SOURCE_FIELDS}
        return _source_form(
            request, shown, action="/catalog/sources", editing=False, error=exc.message
        )
    await session.commit()
    flash(request, f"Источник «{source.name}» добавлен.")
    return RedirectResponse("/catalog/sources", status_code=303)


@router.get("/sources/{source_id:int}/edit", response_class=HTMLResponse)
async def source_edit(
    request: Request, source_id: int, session: SessionDep, user: SourceEditor
) -> Response:
    source = await service.get_source(session, source_id)
    params = get_crypto().decrypt_json(source.params_encrypted)
    values = {"name": source.name, "kind": source.kind}
    if source.kind == "fs":
        values["fs_path"] = params["path"]
    else:  # секреты в форму не отдаём
        values.update(
            s3_endpoint=params["endpoint"], s3_bucket=params["bucket"], s3_prefix=params["prefix"]
        )
    return _source_form(request, values, action=f"/catalog/sources/{source_id}", editing=True)


@router.post("/sources/{source_id:int}")
async def source_update(
    request: Request, source_id: int, session: SessionDep, user: SourceEditor
) -> Response:
    form = {k: str(v) for k, v in (await request.form()).items()}
    try:
        source = await service.save_source(session, form, source_id)
    except (ValidationFailed, Conflict) as exc:
        shown = {k: v for k, v in form.items() if k in SOURCE_FIELDS}
        return _source_form(
            request, shown, action=f"/catalog/sources/{source_id}", editing=True, error=exc.message
        )
    await session.commit()
    flash(request, f"Источник «{source.name}» сохранён.")
    return RedirectResponse("/catalog/sources", status_code=303)


@router.post("/sources/{source_id:int}/test")
async def source_test(
    request: Request, source_id: int, session: SessionDep, user: SourceEditor
) -> Response:
    source = await service.get_source(session, source_id)
    try:
        service.build_connector(source).test_connection()
    except AppError as exc:
        flash(request, f"Источник «{source.name}» недоступен: {exc.message}")
    else:
        flash(request, f"Источник «{source.name}» доступен.")
    return RedirectResponse("/catalog/sources", status_code=303)


@router.post("/sources/{source_id:int}/scan")
async def source_scan(
    request: Request, source_id: int, session: SessionDep, redis: RedisDep, user: SourceEditor
) -> Response:
    source = await service.get_source(session, source_id)
    if not await redis.set(lock_key(source.id), "1", nx=True, ex=3600):
        raise Conflict("Сканирование этого источника уже выполняется.")
    try:
        task = scan_source_task.delay(source.id, user.id)
    except Exception:
        await redis.delete(lock_key(source.id))
        raise AppError("Не удалось запустить сканирование: очередь задач недоступна.") from None
    return RedirectResponse(
        f"/catalog/sources/scan/{task.id}?source={source.name}", status_code=303
    )


@router.get("/sources/scan/{task_id}", response_class=HTMLResponse)
async def scan_status(
    request: Request, task_id: str, redis: RedisDep, user: SourceEditor, source: str = ""
) -> Response:
    progress = await read_progress(redis, task_id)
    finished = progress["state"] in ("done", "failed")
    htmx = request.headers.get("HX-Request") and not request.headers.get(
        "HX-History-Restore-Request"
    )
    return templates.TemplateResponse(
        request,
        "inventory/scan_progress.html" if htmx else "inventory/scan.html",
        {"task_id": task_id, "progress": progress, "finished": finished, "source": source},
    )


def _trace_form(request: Request, error: str | None = None, **values: Any) -> Response:
    return templates.TemplateResponse(
        request,
        "inventory/trace_import.html",
        {"error": error, "values": values},
        status_code=422 if error else 200,
    )


@router.get("/traces/import", response_class=HTMLResponse)
async def trace_import_form(request: Request, user: TraceEditor) -> Response:
    return _trace_form(request, seed="42", share="0.5")


@router.post("/traces/import")
async def trace_import(
    request: Request,
    session: SessionDep,
    user: TraceEditor,
    file: UploadFile,
    seed: Annotated[str, Form()] = "42",
    share: Annotated[str, Form()] = "0.5",
) -> Response:
    try:
        try:
            seed_value, share_value = int(seed), float(share.replace(",", "."))
        except ValueError:
            raise ValidationFailed(
                "Seed — целое число, доля откладываемых — число от 0 до 1."
            ) from None
        data = await file.read(service.MAX_UPLOAD_BYTES + 1)
        trace = await service.import_trace(
            session,
            file.filename or "trace.swf",
            data,
            seed=seed_value,
            deferrable_share=share_value,
        )
    except (ValidationFailed, Conflict) as exc:
        return _trace_form(request, exc.message, seed=seed, share=share)
    await session.commit()
    dropped = trace.report.get("dropped_total", 0)
    flash(
        request,
        f"Трасса «{trace.name}» импортирована: заданий {trace.jobs_count}, "
        f"отброшено строк {dropped}.",
    )
    return RedirectResponse(f"/catalog/traces/{trace.id}", status_code=303)


@router.get("/traces/{trace_id:int}", response_class=HTMLResponse)
async def trace_detail(
    request: Request,
    trace_id: int,
    session: SessionDep,
    user: Annotated[User, Depends(require_role(*SOURCES.view_roles))],
) -> Response:
    trace = await session.get(Trace, trace_id)
    if trace is None:
        raise NotFound("Трасса не найдена.")
    return templates.TemplateResponse(request, "inventory/trace_detail.html", {"trace": trace})
