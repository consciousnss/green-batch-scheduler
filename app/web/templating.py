from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.auth.deps import ensure_csrf
from app.auth.models import ROLE_LABELS
from app.web.menu import menu_for

APP_DIR = Path(__file__).resolve().parent.parent


def _context(request: Request) -> dict[str, Any]:
    session = request.scope.get("session")
    user = getattr(request.state, "user", None)
    return {
        "user": user,
        "role_label": ROLE_LABELS[user.role] if user else "",
        "menu": menu_for(user.role if user else None),
        "csrf_token": ensure_csrf(session) if session is not None else "",
        "flash": session.pop("flash", None) if session is not None else None,
    }


def flash(request: Request, message: str) -> None:
    request.session["flash"] = message


# Шаблоны лежат в app/<module>/templates; имена пространствуются подпапкой модуля.
# Автоэкранирование Jinja2 включено по умолчанию для .html (требование безопасности R20).
templates = Jinja2Templates(
    directory=[str(p) for p in sorted(APP_DIR.glob("*/templates"))],
    context_processors=[_context],
)


def _fmt_bytes(value: int | None) -> str:
    if value is None:
        return ""
    size = float(value)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if size < 1024 or unit == "ТБ":
            return f"{int(size)} {unit}" if unit == "Б" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def _fmt_dt(value: datetime | None) -> str:
    return value.strftime("%d.%m.%Y %H:%M") if value else ""


templates.env.filters["fmt_bytes"] = _fmt_bytes
templates.env.filters["fmt_dt"] = _fmt_dt
