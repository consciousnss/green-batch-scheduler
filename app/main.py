from fastapi import Depends, FastAPI
from starlette.middleware.sessions import SessionMiddleware

from app.audit import listeners
from app.audit.middleware import AccessLogMiddleware
from app.audit.router import router as audit_router
from app.auth.deps import csrf_protect, require_login
from app.auth.router import router as auth_router
from app.backup.router import router as backup_router
from app.catalog.router import router as catalog_router
from app.core.config import get_settings
from app.costs.router import router as costs_router
from app.experiments.router import router as experiments_router
from app.inventory.router import router as inventory_router
from app.lifecycle.router import router as lifecycle_router
from app.redundancy.router import router as redundancy_router
from app.reports.router import router as reports_router
from app.web.errors import register_error_handlers
from app.web.router import router as web_router


def create_app() -> FastAPI:
    settings = get_settings()
    listeners.install()
    # Порядок зависимостей важен: сначала вход (401 → /login), затем CSRF
    app = FastAPI(
        title="green-batch-scheduler",
        dependencies=[Depends(require_login), Depends(csrf_protect)],
    )
    register_error_handlers(app)
    app.include_router(web_router)
    app.include_router(auth_router)
    app.include_router(audit_router)
    # inventory раньше catalog: конкретные маршруты (/catalog/sources/new)
    # должны совпасть раньше общих (/catalog/{entity})
    app.include_router(inventory_router)
    app.include_router(experiments_router)
    app.include_router(redundancy_router)
    app.include_router(costs_router)
    app.include_router(reports_router)
    app.include_router(backup_router)
    app.include_router(lifecycle_router)
    app.include_router(catalog_router)
    # Последний добавленный — внешний: сессия оборачивает журнал доступа
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        max_age=settings.session_max_age_s,
        same_site="lax",
        https_only=False,  # TODO(M8): включить за TLS-терминатором на демо-стенде
    )
    return app


app = create_app()
