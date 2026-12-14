"""Circuit breakers and a sliding retry budget for Storefront upstream RPCs."""

from collections import deque
from collections.abc import Awaitable, Callable
from time import monotonic

import grpc
from kernel_platform.resilience import CircuitBreaker
from observability_core.trace_context import inject_trace_context

from infrastructure.settings import Settings

_TRANSIENT = frozenset(
    (
        grpc.StatusCode.UNAVAILABLE,
        grpc.StatusCode.DEADLINE_EXCEEDED,
        grpc.StatusCode.INTERNAL,
    )
)


class GrpcCircuitOpen(Exception):
    """The upstream is temporarily unavailable while its breaker is open."""


class ReadRetryBudget:
    def __init__(
        self,
        ratio: float = 0.05,
        min_requests: int = 20,
        *,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._ratio = ratio
        self._min_requests = min_requests
        self._clock = clock
        self._requests: deque[float] = deque()
        self._retries: deque[float] = deque()

    def record_read(self) -> None:
        now = self._clock()
        self._prune(now)
        self._requests.append(now)

    def consume(self) -> bool:
        now = self._clock()
        self._prune(now)
        count = len(self._requests)
        limit = int(max(count, self._min_requests) * self._ratio)
        if count >= self._min_requests and self._ratio > 0:
            limit = max(1, limit)
        if len(self._retries) >= limit:
            return False
        self._retries.append(now)
        return True

    def _prune(self, now: float) -> None:
        cutoff = now - 10
        for timestamps in (self._requests, self._retries):
            while timestamps and timestamps[0] < cutoff:
                timestamps.popleft()


class GrpcCallExecutor:
    def __init__(
        self,
        breaker: CircuitBreaker,
        retry_budget: ReadRetryBudget,
    ) -> None:
        self._breaker = breaker
        self._retry_budget = retry_budget

    @classmethod
    def configured(cls, client: str, settings: Settings) -> GrpcCallExecutor:
        return cls(
            CircuitBreaker(
                client,
                threshold=settings.storefront_circuit_breaker_failure_threshold,
                break_seconds=settings.storefront_circuit_breaker_break_seconds,
            ),
            ReadRetryBudget(
                settings.storefront_read_retry_budget_ratio,
                settings.storefront_read_retry_budget_min_requests,
            ),
        )

    async def execute[T](
        self,
        call: Callable[..., Awaitable[T]],
        request: object,
        *,
        timeout: float,
        metadata: tuple[tuple[str, str], ...],
        retry_read: bool,
    ) -> T:
        if retry_read:
            self._retry_budget.record_read()
        headers = tuple((inject_trace_context() | dict(metadata)).items())
        retrying = False
        while True:
            permit = self._breaker.acquire()
            if permit is None:
                raise GrpcCircuitOpen
            if retrying:
                self._breaker.record_retry()
            failed: bool | None = None
            try:
                response = await call(request, timeout=timeout, metadata=headers)
                failed = False
                return response
            except grpc.aio.AioRpcError as exc:
                failed = exc.code() in _TRANSIENT
                if (
                    retrying
                    or not retry_read
                    or exc.code() != grpc.StatusCode.UNAVAILABLE
                    or not self._retry_budget.consume()
                ):
                    raise
            finally:
                self._breaker.complete(permit, failed=failed)
            retrying = True
