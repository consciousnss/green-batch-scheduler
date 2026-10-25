"""Приложение Celery: брокер и бэкенд результатов — Redis."""

from celery import Celery

from app.core.config import get_settings


def create_celery() -> Celery:
    redis_url = get_settings().redis_url
    celery = Celery(
        "green_batch",
        broker=redis_url,
        backend=redis_url,
        include=["app.core.tasks", "app.inventory.tasks", "app.experiments.tasks"],
    )
    celery.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        task_track_started=True,
    )
    return celery


celery_app = create_celery()
