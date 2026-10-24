from app.core.celery_app import celery_app


@celery_app.task(name="core.ping")  # type: ignore[untyped-decorator]  # у celery нет типов
def ping() -> str:
    """Проверка связки worker ↔ брокер."""
    return "pong"
