from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.web.health import check_db, check_redis
from app.web.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html")


@router.get("/about", response_class=HTMLResponse)
async def about(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> HTMLResponse:
    fields = [
        ("ФИО", settings.author_name),
        ("Группа", settings.author_group),
        ("Контакты", settings.author_contacts),
        ("Опыт", settings.author_experience),
        ("Даты выполнения работ", settings.author_dates),
    ]
    return templates.TemplateResponse(request, "about.html", {"fields": fields})


@router.get("/health")
async def health(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JSONResponse:
    checks = {
        "db": await check_db(session),
        "redis": await check_redis(settings.redis_url),
    }
    ok = all(checks.values())
    return JSONResponse(
        {"status": "ok" if ok else "degraded", **checks}, status_code=200 if ok else 503
    )
