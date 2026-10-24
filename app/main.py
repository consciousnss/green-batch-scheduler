from fastapi import FastAPI

from app.web.errors import register_error_handlers
from app.web.router import router


def create_app() -> FastAPI:
    app = FastAPI(title="green-batch-scheduler")
    register_error_handlers(app)
    app.include_router(router)
    return app


app = create_app()
