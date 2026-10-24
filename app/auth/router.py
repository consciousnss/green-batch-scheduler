from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from redis.asyncio import Redis

from app.auth import service
from app.auth.deps import SessionDep, ensure_csrf, require_role
from app.auth.models import ROLE_LABELS, Role, User
from app.auth.ratelimit import LoginRateLimiter
from app.core.config import Settings, get_settings
from app.core.redis import get_redis
from app.web.templating import flash, templates

router = APIRouter()

SettingsDep = Annotated[Settings, Depends(get_settings)]
RedisDep = Annotated[Redis, Depends(get_redis)]
AdminDep = Annotated[User, Depends(require_role(Role.ADMIN))]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/login", response_class=HTMLResponse)
async def login_form(request: Request) -> Response:
    if request.session.get("user_id"):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "auth/login.html", {"error": None})


@router.post("/login")
async def login_submit(
    request: Request,
    session: SessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    login: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    ip = _client_ip(request)
    limiter = (
        LoginRateLimiter(redis, settings.login_max_failures, settings.login_block_s)
        if settings.login_rate_limit_enabled
        else None
    )
    if limiter:
        await limiter.check(ip)
    user = await service.authenticate(session, login, password)
    if user is None:
        if limiter:
            await limiter.register_failure(ip)
        return templates.TemplateResponse(
            request, "auth/login.html", {"error": "Неверный логин или пароль."}, status_code=401
        )
    if limiter:
        await limiter.reset(ip)
    request.session.clear()  # новая сессия при входе (защита от фиксации сессии)
    request.session["user_id"] = user.id
    ensure_csrf(request.session)
    return RedirectResponse("/", status_code=303)


@router.post("/logout")
async def logout(request: Request) -> Response:
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/admin/users", response_class=HTMLResponse)
async def users_page(request: Request, session: SessionDep, admin: AdminDep) -> Response:
    return templates.TemplateResponse(
        request,
        "auth/users.html",
        {"users": await service.list_users(session), "roles": ROLE_LABELS},
    )


@router.post("/admin/users")
async def users_create(
    request: Request,
    session: SessionDep,
    admin: AdminDep,
    login: Annotated[str, Form()],
    password: Annotated[str, Form()],
    role: Annotated[Role, Form()],
) -> Response:
    user = await service.create_user(session, login, password, role)
    await session.commit()
    flash(request, f"Пользователь «{user.login}» создан.")
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/users/{user_id}/role")
async def users_change_role(
    request: Request,
    user_id: int,
    session: SessionDep,
    admin: AdminDep,
    role: Annotated[Role, Form()],
) -> Response:
    user = await service.change_role(session, admin.id, user_id, role)
    await session.commit()
    flash(request, f"Роль пользователя «{user.login}» изменена на «{ROLE_LABELS[role]}».")
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/users/{user_id}/active")
async def users_set_active(
    request: Request,
    user_id: int,
    session: SessionDep,
    admin: AdminDep,
    active: Annotated[bool, Form()] = False,
) -> Response:
    user = await service.set_active(session, admin.id, user_id, active)
    await session.commit()
    state = "активирован" if active else "отключён"
    flash(request, f"Пользователь «{user.login}» {state}.")
    return RedirectResponse("/admin/users", status_code=303)
