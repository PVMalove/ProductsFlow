from asyncio import Lock, sleep
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from time import monotonic

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class RatePolicy(StrEnum):
    STRICT_WRITE = "strict-write"
    SEARCH = "search"
    UPLOAD = "upload"
    WEBHOOK = "webhook"


@dataclass(frozen=True)
class RateLimits:
    per_minute: int = 600
    queue_limit: int = 0
    policies: Mapping[RatePolicy, int] = field(
        default_factory=lambda: {
            RatePolicy.STRICT_WRITE: 60,
            RatePolicy.SEARCH: 120,
            RatePolicy.UPLOAD: 30,
            RatePolicy.WEBHOOK: 300,
        }
    )

    def __post_init__(self) -> None:
        if not all(1 <= limit <= 1_000_000 for limit in self.policies.values()) or not (
            1 <= self.per_minute <= 1_000_000
        ):
            raise ValueError("Per-minute limits must be between 1 and 1000000")
        if not 0 <= self.queue_limit <= 1_000:
            raise ValueError("Queue limit must be between 0 and 1000")


@dataclass
class _WaitingQueue:
    lock: Lock = field(default_factory=Lock)
    waiting: int = 0


class RateLimitMiddleware:
    """Apply fixed per-IP limits to one ASGI process."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        select_policy: Callable[[Scope], RatePolicy | None] = lambda scope: None,
        limits: RateLimits | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._app = app
        self._select_policy = select_policy
        self._limits = limits or RateLimits()
        self._clock = clock
        self._window = -1
        self._counts: dict[tuple[str, RatePolicy | None], int] = {}
        self._queues: dict[tuple[str, RatePolicy | None], _WaitingQueue] = {}

    def _permit(self, key: tuple[str, RatePolicy | None], limit: int) -> bool:
        now = int(self._clock() // 60)
        if now != self._window:
            self._window = now
            self._counts.clear()
        used = self._counts.get(key, 0)
        if used >= limit:
            return False
        self._counts[key] = used + 1
        return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path = scope["path"].lower()
        infrastructure = path in {"/health", "/metrics"} or path.startswith("/health/")
        if infrastructure or await self._allow_request(scope):
            await self._app(scope, receive, send)
            return

        await JSONResponse(
            {
                "type": "https://httpstatuses.com/429",
                "title": "Too Many Requests",
                "status": 429,
                "code": "rate_limit_exceeded",
                "detail": "Rate limit exceeded. Retry later.",
            },
            status_code=429,
            media_type="application/problem+json",
            headers={"Retry-After": "60"},
        )(scope, receive, send)

    async def _take(self, key: tuple[str, RatePolicy | None], limit: int) -> bool:
        queue = self._queues.get(key)
        if queue is None and self._permit(key, limit):
            return True
        if self._limits.queue_limit == 0:
            return False
        if queue is None:
            queue = _WaitingQueue()
            self._queues[key] = queue
        if queue.waiting >= self._limits.queue_limit:
            return False
        queue.waiting += 1
        try:
            async with queue.lock:
                while not self._permit(key, limit):
                    delay = (self._window + 1) * 60 - self._clock()
                    await sleep(max(delay, 0))
                return True
        finally:
            queue.waiting -= 1
            if queue.waiting == 0:
                del self._queues[key]

    async def _allow_request(self, scope: Scope) -> bool:
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        if not await self._take((ip, None), self._limits.per_minute):
            return False
        policy = self._select_policy(scope)
        limit = self._limits.policies.get(policy) if policy is not None else None
        return limit is None or await self._take((ip, policy), limit)
