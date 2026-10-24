"""Ограничение числа неудачных попыток входа с одного IP (Redis, ключ `rl:login:{ip}`)."""

from redis.asyncio import Redis

from app.core.errors import TooManyRequests


class LoginRateLimiter:
    def __init__(self, redis: Redis, max_failures: int, block_s: int) -> None:
        self._redis = redis
        self._max = max_failures
        self._block_s = block_s

    @staticmethod
    def _key(ip: str) -> str:
        return f"rl:login:{ip}"

    async def check(self, ip: str) -> None:
        count = await self._redis.get(self._key(ip))
        if count is not None and int(count) >= self._max:
            minutes = max(self._block_s // 60, 1)
            raise TooManyRequests(
                f"Слишком много неудачных попыток входа. Повторите через {minutes} мин."
            )

    async def register_failure(self, ip: str) -> None:
        key = self._key(ip)
        if await self._redis.incr(key) == 1:
            await self._redis.expire(key, self._block_s)

    async def reset(self, ip: str) -> None:
        await self._redis.delete(self._key(ip))
