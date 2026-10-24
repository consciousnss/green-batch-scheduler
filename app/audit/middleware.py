"""Журнал доступа: запись каждого обращения к маршрутам (кроме служебных)."""

import logging
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.audit.models import AccessLog
from app.core.clock import Clock, SystemClock
from app.core.db import session_scope

log = logging.getLogger(__name__)

SKIP_PATHS = frozenset({"/health"})


class AccessLogMiddleware(BaseHTTPMiddleware):
    clock: Clock = SystemClock()

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        session = request.scope.get("session") or {}
        uid_before = session.get("user_id")
        response = await call_next(request)
        if request.url.path not in SKIP_PATHS:
            user = getattr(request.state, "user", None)
            user_id = user.id if user is not None else uid_before
            try:
                async with session_scope() as db:
                    db.add(
                        AccessLog(
                            ts=self.clock.now(),
                            user_id=user_id,
                            method=request.method,
                            route=request.url.path[:512],
                            status=response.status_code,
                        )
                    )
                    await db.commit()
            except Exception:
                # Сбой журнала не должен ронять запрос
                log.exception("Не удалось записать журнал доступа")
        return response
