"""Зависимости FastAPI: вход, роли, CSRF."""

import secrets
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.context import current_actor_id
from app.auth import service
from app.auth.models import Role, User
from app.core.db import get_session
from app.core.errors import Forbidden, NotAuthenticated

PUBLIC_PATHS = frozenset({"/login", "/health"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def ensure_csrf(session: MutableMapping[str, Any]) -> str:
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return str(token)


async def require_login(request: Request, session: SessionDep) -> None:
    """Глобальная зависимость: всё закрыто, кроме публичных маршрутов."""
    request.state.user = None
    if request.url.path in PUBLIC_PATHS:
        return
    http_session = request.scope["session"]
    user_id = http_session.get("user_id")
    user = await service.get_user(session, user_id) if user_id else None
    if user is None or not user.is_active:
        http_session.clear()
        raise NotAuthenticated()
    request.state.user = user
    current_actor_id.set(user.id)


async def csrf_protect(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    expected = request.scope["session"].get("csrf")
    supplied = request.headers.get("X-CSRF-Token")
    if not supplied:
        content_type = request.headers.get("content-type", "")
        if content_type.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            supplied = (await request.form()).get("csrf_token")  # type: ignore[assignment]
    if not expected or not supplied or not secrets.compare_digest(str(supplied), str(expected)):
        raise Forbidden("Недействительный CSRF-токен. Обновите страницу и повторите действие.")


def current_user(request: Request) -> User:
    user = getattr(request.state, "user", None)
    if user is None:
        raise NotAuthenticated()
    return user  # type: ignore[no-any-return]


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(*roles: Role) -> Callable[..., Awaitable[User]]:
    """Проверка роли на каждом эндпоинте: `user = Depends(require_role(Role.ADMIN))`."""
    allowed = frozenset(roles)

    async def dependency(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise Forbidden()
        return user

    return dependency
