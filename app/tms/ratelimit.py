"""Per-key async token bucket with customer-first priority ordering."""

import asyncio
import hashlib
import time
from collections import deque


class _Bucket:
    def __init__(self, rate_per_minute: float, capacity: float | None = None) -> None:
        self.rate_per_second = max(rate_per_minute / 60.0, 0.01)
        self.capacity = capacity if capacity is not None else max(1.0, rate_per_minute / 5.0)
        self.tokens = self.capacity
        self.updated_at = time.monotonic()
        self.high_waiters: deque[asyncio.Future[None]] = deque()
        self.low_waiters: deque[asyncio.Future[None]] = deque()

    def refill(self) -> None:
        now = time.monotonic()
        elapsed = max(0.0, now - self.updated_at)
        self.updated_at = now
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate_per_second)

    def wait_time_for_one(self) -> float:
        self.refill()
        if self.tokens >= 1.0:
            return 0.0
        return (1.0 - self.tokens) / self.rate_per_second


class KeyedRateLimiter:
    """Async token bucket keyed by API key hash (never stores raw keys)."""

    def __init__(
        self,
        rate_per_minute: float = 25.0,
        capacity: float | None = None,
    ) -> None:
        self.rate_per_minute = rate_per_minute
        self.capacity = capacity
        self._buckets: dict[str, _Bucket] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def _key_id(api_key: str) -> str:
        return hashlib.sha256((api_key or "anon").encode("utf-8")).hexdigest()[:16]

    def _get_bucket(self, api_key: str) -> tuple[_Bucket, asyncio.Lock]:
        kid = self._key_id(api_key)
        if kid not in self._buckets:
            self._buckets[kid] = _Bucket(self.rate_per_minute, self.capacity)
            self._locks[kid] = asyncio.Lock()
        return self._buckets[kid], self._locks[kid]

    async def acquire(self, api_key: str, priority: str = "high") -> None:
        """Wait for a token. High-priority (customer) calls jump ahead of low (sync)."""
        bucket, lock = self._get_bucket(api_key)
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[None] = loop.create_future()
        is_high = priority == "high"
        queue = bucket.high_waiters if is_high else bucket.low_waiters
        queue.append(waiter)

        try:
            async with lock:
                while True:
                    # Wait until we are at the head of the highest non-empty queue
                    head_is_me = (
                        bool(bucket.high_waiters) and bucket.high_waiters[0] is waiter
                    ) or (
                        not bucket.high_waiters
                        and bool(bucket.low_waiters)
                        and bucket.low_waiters[0] is waiter
                    )
                    if not head_is_me:
                        await asyncio.sleep(0.01)
                        continue
                    wait = bucket.wait_time_for_one()
                    if wait <= 0.0:
                        bucket.tokens -= 1.0
                        queue.popleft()
                        if not waiter.done():
                            waiter.set_result(None)
                        return
                    await asyncio.sleep(wait)
        except BaseException:
            if waiter in queue:
                queue.remove(waiter)
            raise
