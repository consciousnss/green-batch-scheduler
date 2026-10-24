"""Глобальные обработчики ошибок: toast для HTMX, страница ошибки для обычных запросов."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import AppError
from app.web.templating import templates

log = logging.getLogger(__name__)

_HTTP_MESSAGES = {
    401: "Требуется вход в систему.",
    403: "Недостаточно прав для этого действия.",
    404: "Страница не найдена.",
}


def _render(request: Request, status: int, message: str) -> Response:
    if request.headers.get("HX-Request"):
        response = templates.TemplateResponse(
            request, "partials/toast.html", {"message": message, "level": "error"}, status
        )
        response.headers["HX-Retarget"] = "#toasts"
        response.headers["HX-Reswap"] = "beforeend"
        return response
    return templates.TemplateResponse(
        request, "error.html", {"status": status, "message": message}, status
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> Response:
        if exc.status_code == 401:
            if request.headers.get("HX-Request"):
                return Response(status_code=200, headers={"HX-Redirect": "/login"})
            return RedirectResponse("/login", status_code=303)
        return _render(request, exc.status_code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
        return _render(request, 422, "Некорректные данные формы. Проверьте введённые значения.")

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
        message = _HTTP_MESSAGES.get(exc.status_code, "Не удалось выполнить запрос.")
        return _render(request, exc.status_code, message)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> Response:
        log.exception("Необработанная ошибка: %s %s", request.method, request.url.path)
        return _render(request, 500, "Внутренняя ошибка. Попробуйте позже.")
