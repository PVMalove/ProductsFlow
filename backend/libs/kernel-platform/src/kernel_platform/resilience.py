"""Circuit breaker and bounded retries for idempotent upstream HTTP calls."""

import asyncio
import random
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from threading import Lock
from time import monotonic

import httpx
from opentelemetry import metrics

_meter = metrics.get_meter("ProductsFlow.Http.Resilience")
_transitions = _meter.create_counter("http.resilience.circuit_breaker.transitions")
_rejected = _meter.create_counter("http.resilience.circuit_breaker.rejected")
_retries = _meter.create_counter("http.resilience.retries")


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True)
class _Permit:
    generation: int
    probe: bool


class CircuitBreaker:
    def __init__(
        self,
        client: str,
        *,
        threshold: int = 5,
        break_seconds: float = 15,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if not client.strip() or threshold < 1 or break_seconds <= 0:
            raise ValueError(
                "Client, failure threshold, and break duration are required"
            )
        self._labels = {"client": client}
        self._threshold = threshold
        self._break_seconds = break_seconds
        self._clock = clock
        self._lock = Lock()
        self._state = CircuitState.CLOSED
        self._generation = 0
        self._failures = 0
        self._reopen_at = 0.0

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._state

    def acquire(self) -> _Permit | None:
        with self._lock:
            if self._state is CircuitState.CLOSED:
                return _Permit(self._generation, False)
            if self._state is CircuitState.OPEN and self._clock() >= self._reopen_at:
                self._transition(CircuitState.HALF_OPEN)
                return _Permit(self._generation, True)
            _rejected.add(1, self._labels)
            return None

    def complete(self, permit: _Permit, *, failed: bool | None) -> None:
        with self._lock:
            if permit.generation != self._generation:
                return
            if failed is None:
                if permit.probe:
                    self._transition(CircuitState.OPEN)
                return
            if not failed:
                self._failures = 0
                if permit.probe:
                    self._transition(CircuitState.CLOSED)
                return
            self._failures += 1
            if permit.probe or self._failures >= self._threshold:
                self._reopen_at = self._clock() + self._break_seconds
                self._transition(CircuitState.OPEN)

    def record_retry(self) -> None:
        _retries.add(1, self._labels)

    def _transition(self, current: CircuitState) -> None:
        _transitions.add(1, {**self._labels, "from": self._state, "to": current})
        self._state = current
        self._generation += 1


class CircuitOpen(httpx.TransportError):
    """An upstream call was rejected while its circuit breaker was open."""


class ResilientTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport,
        breaker: CircuitBreaker,
        *,
        max_retries: int = 2,
        base_delay: float = 0.1,
        max_delay: float = 2.0,
    ) -> None:
        if not 0 <= max_retries <= 10 or not 0 < base_delay <= max_delay:
            raise ValueError("Invalid HTTP retry limits")
        self._transport = transport
        self._breaker = breaker
        self._max_retries = max_retries
        self._base_delay = base_delay
        self._max_delay = max_delay

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        attempts = self._max_retries + 1 if _repeatable(request) else 1
        for attempt in range(attempts):
            permit = self._breaker.acquire()
            if permit is None:
                raise CircuitOpen(
                    "Circuit breaker is open for upstream HTTP client", request=request
                )
            retry_after = None
            try:
                response = await self._transport.handle_async_request(request)
            except httpx.TransportError:
                self._breaker.complete(permit, failed=True)
                if attempt == attempts - 1:
                    raise
            except BaseException:
                self._breaker.complete(permit, failed=None)
                raise
            else:
                failed = (
                    response.status_code in {408, 429} or response.status_code >= 500
                )
                self._breaker.complete(permit, failed=failed)
                if not failed or attempt == attempts - 1:
                    return response
                retry_after = response.headers.get("retry-after")
                await response.aclose()

            self._breaker.record_retry()
            await asyncio.sleep(self._delay(attempt, retry_after))
        raise AssertionError("Retry loop ended without a result")

    def _delay(self, attempt: int, retry_after: str | None) -> float:
        if (
            retry_after is not None
            and retry_after.strip().isascii()
            and retry_after.strip().isdigit()
        ):
            return min(float(retry_after), self._max_delay)
        return random.uniform(0, min(self._base_delay * 2**attempt, self._max_delay))

    async def aclose(self) -> None:
        await self._transport.aclose()


def _repeatable(request: httpx.Request) -> bool:
    if request.method not in {"GET", "HEAD", "OPTIONS", "PUT", "DELETE"}:
        return False
    try:
        return not request.content
    except httpx.RequestNotRead:
        return False
