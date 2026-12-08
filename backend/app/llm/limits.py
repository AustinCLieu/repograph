"""Usage protection for Ask, stored in Redis so it holds across API processes.

- Per-client rate limits: fixed windows per minute and per UTC day, keyed by a hash of the client address.
- A server-wide daily cap, so many clients together can't exhaust the provider quota.
- A server-wide cap on simultaneous LLM requests (a Redis semaphore whose slots expire on their own if an
  API process dies mid-request).

Fails closed: if Redis is unreachable, Ask is refused rather than run without limits.
Requests rejected by the per-minute limit don't count toward the daily limits, so a client hammering the
endpoint can't use up its own daily allowance or the server-wide one with rejected requests.
"""

import hashlib
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

import redis

from app.config import Settings

logger = logging.getLogger(__name__)

_PREFIX = "repograph:ask"
_DAY = 86_400


class AskLimitExceeded(Exception):
    """A usage limit was hit. Maps to `status_code` with a Retry-After header."""

    def __init__(self, status_code: int, message: str, retry_after: int):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.retry_after = max(1, retry_after)


class AskLimiterUnavailable(Exception):
    """Redis can't be reached, so usage can't be checked and Ask is refused."""

    message = "Ask is temporarily unavailable because its usage limiter can't reach Redis. Try again shortly."


@lru_cache
def _client_for(url: str) -> redis.Redis:
    # Short timeouts: a dead Redis should fail the request quickly, not hang it.
    return redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)


def get_redis(settings: Settings) -> redis.Redis:
    return _client_for(settings.redis_url)


def client_key(address: str | None) -> str:
    """Stable, non-reversible id for a client address (raw IPs are not stored in Redis)."""
    return hashlib.sha256((address or "unknown").encode()).hexdigest()[:16]


def _seconds(seconds: float) -> str:
    n = max(1, int(seconds + 0.999))
    if n < 120:
        return f"{n} second{'s' if n != 1 else ''}"
    if n < 7200:
        return f"{n // 60} minutes"
    return f"{n // 3600} hours"


class AskLimiter:
    def __init__(self, client: redis.Redis, settings: Settings, clock=time.time):
        self.redis = client
        self.settings = settings
        self.clock = clock

    @property
    def slot_ttl(self) -> int:
        """Longest an LLM call can run (timeout + one retry + backoff), plus margin."""
        return int(self.settings.llm_timeout_seconds * 2) + 30

    def _incr(self, key: str, ttl: int) -> int:
        pipe = self.redis.pipeline(transaction=True)
        pipe.incr(key)
        pipe.expire(key, ttl)
        count, _ = pipe.execute()
        return int(count)

    def check_rate(self, client: str) -> None:
        """Count one Ask request for `client`; raise AskLimitExceeded if a limit is exceeded."""
        s = self.settings
        now = self.clock()
        minute, day = int(now // 60), int(now // _DAY)
        until_next_minute = 60 - now % 60
        until_next_day = _DAY - now % _DAY
        try:
            if self._incr(f"{_PREFIX}:rate:{client}:m:{minute}", 120) > s.ask_rate_limit_per_minute:
                raise AskLimitExceeded(
                    429,
                    f"Too many questions. You can ask {s.ask_rate_limit_per_minute} per minute; "
                    f"try again in {_seconds(until_next_minute)}.",
                    int(until_next_minute + 0.999),
                )
            day_key = f"{_PREFIX}:rate:{client}:d:{day}"
            if self._incr(day_key, 2 * _DAY) > s.ask_rate_limit_per_day:
                raise AskLimitExceeded(
                    429,
                    f"You've reached the daily limit of {s.ask_rate_limit_per_day} questions. "
                    f"Try again in {_seconds(until_next_day)}.",
                    int(until_next_day + 0.999),
                )
            if self._incr(f"{_PREFIX}:global:d:{day}", 2 * _DAY) > s.ask_global_limit_per_day:
                self.redis.decr(day_key)  # not this client's fault: don't charge its daily allowance
                raise AskLimitExceeded(
                    429,
                    "Ask has reached this server's daily question limit. "
                    f"Try again in {_seconds(until_next_day)}.",
                    int(until_next_day + 0.999),
                )
        except redis.RedisError as exc:
            logger.error("Ask rate limiter: Redis unavailable (%s)", exc.__class__.__name__)
            raise AskLimiterUnavailable from exc

    @contextmanager
    def slot(self) -> Iterator[None]:
        """Hold one of `ask_max_concurrent` server-wide LLM slots for the duration of the block."""
        key = f"{_PREFIX}:inflight"
        token = uuid.uuid4().hex
        now = self.clock()
        try:
            pipe = self.redis.pipeline(transaction=True)
            pipe.zremrangebyscore(key, "-inf", now - self.slot_ttl)  # slots left by crashed processes
            pipe.zadd(key, {token: now})
            # Count slots held, including ours, atomically with the add. (Not ZRANK: requests with equal
            # timestamps tie-break on the random token, which could admit more than the cap.) A rejected
            # request may briefly hold an entry until its ZREM, which can only cause a spurious "busy",
            # never admit too many.
            pipe.zcard(key)
            pipe.expire(key, self.slot_ttl)
            _, _, held, _ = pipe.execute()
            if held > self.settings.ask_max_concurrent:
                self.redis.zrem(key, token)
                raise AskLimitExceeded(
                    503, "Ask is busy answering other questions. Try again in a few seconds.", 5
                )
        except redis.RedisError as exc:
            logger.error("Ask concurrency limiter: Redis unavailable (%s)", exc.__class__.__name__)
            raise AskLimiterUnavailable from exc
        try:
            yield
        finally:
            try:
                self.redis.zrem(key, token)
            except redis.RedisError:
                logger.warning(
                    "Ask concurrency limiter: couldn't release a slot; it expires in %ss", self.slot_ttl
                )
