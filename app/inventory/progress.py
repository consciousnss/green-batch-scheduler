"""Прогресс фоновых задач: хеш в Redis `scan:{task_id}:progress`, который опрашивает UI."""

from typing import Protocol

from redis.asyncio import Redis

TTL_S = 3600


def progress_key(task_id: str) -> str:
    return f"scan:{task_id}:progress"


def lock_key(source_id: int) -> str:
    return f"scan:lock:{source_id}"


class ProgressSink(Protocol):
    async def update(self, state: str, done: int, total: int | None, message: str = "") -> None: ...


class RedisProgress:
    def __init__(self, redis: Redis, task_id: str, key: str | None = None) -> None:
        self._redis = redis
        self._key = key or progress_key(task_id)

    async def update(self, state: str, done: int, total: int | None, message: str = "") -> None:
        await self._redis.hset(  # type: ignore[misc]
            self._key,
            mapping={
                "state": state,
                "done": done,
                "total": -1 if total is None else total,
                "message": message,
            },
        )
        await self._redis.expire(self._key, TTL_S)


async def read_progress(
    redis: Redis, task_id: str, key: str | None = None
) -> dict[str, str | int | None]:
    data = await redis.hgetall(key or progress_key(task_id))  # type: ignore[misc]
    if not data:
        return {"state": "pending", "done": 0, "total": None, "message": ""}
    total = int(data.get("total", -1))
    return {
        "state": data.get("state", "pending"),
        "done": int(data.get("done", 0)),
        "total": None if total < 0 else total,
        "message": data.get("message", ""),
    }
