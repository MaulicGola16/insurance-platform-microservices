"""Fixed-window rate limiting (BR-8).

Counters in Redis DB 1 under `gw:rl:`; in memory when Redis is not configured.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog
from redis.exceptions import RedisError

log = structlog.get_logger()
WINDOW_SECONDS = 60


@dataclass(frozen=True)
class RateResult:
    name: str
    allowed: bool
    limit: int
    remaining: int
    reset: int  # seconds until the window resets


class LimiterUnavailable(Exception):
    pass


class RateLimiter:
    def __init__(self, redis: Any | None, fail_open: bool, clock: Callable[[], float] = time.time) -> None:
        self.redis = redis
        self.fail_open = fail_open
        self.clock = clock
        self._memory: dict[str, int] = {}

    async def hit(self, name: str, ident: str, limit: int) -> RateResult:
        now = self.clock()
        window = int(now // WINDOW_SECONDS) * WINDOW_SECONDS
        reset = max(1, window + WINDOW_SECONDS - int(now))
        key = f"gw:rl:{name}:{ident}:{window}"
        if self.redis is None:
            count = self._memory_incr(key, window)
        else:
            try:
                async with self.redis.pipeline(transaction=True) as pipe:
                    pipe.incr(key)
                    pipe.expire(key, WINDOW_SECONDS + 1)
                    count = int((await pipe.execute())[0])
            except (RedisError, OSError) as e:
                if self.fail_open:
                    log.warning("redis.unavailable", limiter=name, error=type(e).__name__)
                    return RateResult(name, True, limit, limit, reset)
                raise LimiterUnavailable(str(e)) from e
        return RateResult(name, count <= limit, limit, max(0, limit - count), reset)

    def _memory_incr(self, key: str, window: int) -> int:
        if len(self._memory) > 10_000:  # drop counters from past windows
            self._memory = {k: v for k, v in self._memory.items() if k.endswith(f":{window}")}
        self._memory[key] = self._memory.get(key, 0) + 1
        return self._memory[key]


def headers_for(result: RateResult) -> list[tuple[bytes, bytes]]:
    """IETF draft-7 RateLimit headers."""
    return [
        (b"ratelimit-policy", f"{result.limit};w={WINDOW_SECONDS}".encode()),
        (b"ratelimit", f"limit={result.limit}, remaining={result.remaining}, reset={result.reset}".encode()),
    ]
