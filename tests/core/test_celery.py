from app.core.celery_app import celery_app
from app.core.tasks import ping


def test_ping_task_runs_eagerly() -> None:
    celery_app.conf.task_always_eager = True
    try:
        assert ping.delay().get() == "pong"
    finally:
        celery_app.conf.task_always_eager = False


def test_broker_is_redis() -> None:
    assert celery_app.conf.broker_url.startswith("redis://")
