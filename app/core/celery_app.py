"""Приложение Celery: брокер и бэкенд результатов — Redis."""

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings


def create_celery() -> Celery:
    redis_url = get_settings().redis_url
    celery = Celery(
        "green_batch",
        broker=redis_url,
        backend=redis_url,
        include=[
            "app.core.tasks",
            "app.inventory.tasks",
            "app.experiments.tasks",
            "app.reports.tasks",
            "app.backup.tasks",
            "app.lifecycle.tasks",
        ],
    )
    celery.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        task_track_started=True,
        beat_schedule={
            "reports-daily-snapshot": {
                "task": "reports.snapshot",
                "schedule": crontab(hour=3, minute=0),
            },
            "lifecycle-daily": {
                "task": "lifecycle.evaluate",
                "schedule": crontab(hour=3, minute=30),
            },
            "backup-nightly": {
                "task": "backup.nightly",
                "schedule": crontab(hour=2, minute=30),
            },
        },
    )
    return celery


celery_app = create_celery()
