"""Prometheus instrumentation for Support command and query handlers."""

import asyncio
from collections.abc import Iterable
from time import perf_counter
from typing import Literal, Protocol

from kernel_domain.result import Result
from opentelemetry import metrics
from prometheus_client import Counter, Histogram
from prometheus_client.core import Metric

_LABELS = ("handler", "kind", "outcome", "error_type")
_meter = metrics.get_meter("ProductsFlow.Support.Application", "1.0.0")
_requests = _meter.create_counter("support.cqrs.requests", unit="{request}")
_duration = _meter.create_histogram("support.cqrs.duration_ms", unit="ms")


class Handler[Request, Response](Protocol):
    async def execute(self, request: Request, /) -> Response: ...


class SupportApplicationMetrics:
    def __init__(self) -> None:
        self._requests = Counter(
            "support_cqrs_requests",
            "Completed Support commands and queries.",
            labelnames=_LABELS,
            registry=None,
        )
        self._duration = Histogram(
            "support_cqrs_duration_ms",
            "Support command and query duration in milliseconds.",
            labelnames=_LABELS,
            registry=None,
            buckets=(1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000),
        )

    def collect(self) -> Iterable[Metric]:
        yield from self._requests.collect()
        yield from self._duration.collect()

    def record(
        self,
        handler: str,
        kind: Literal["command", "query"],
        outcome: str,
        error_type: str,
        elapsed_ms: float,
    ) -> None:
        labels = (handler, kind, outcome, error_type)
        self._requests.labels(*labels).inc()
        self._duration.labels(*labels).observe(elapsed_ms)
        attributes = dict(zip(_LABELS, labels, strict=True))
        _requests.add(1, attributes)
        _duration.record(elapsed_ms, attributes)


class ObservedHandler[Request, Response]:
    def __init__(
        self,
        handler: Handler[Request, Response],
        metrics: SupportApplicationMetrics,
        *,
        kind: Literal["command", "query"],
    ) -> None:
        self._handler = handler
        self._metrics = metrics
        self._kind = kind

    async def execute(self, request: Request) -> Response:
        started = perf_counter()
        outcome = "success"
        error_type = "none"
        try:
            response = await self._handler.execute(request)
            if isinstance(response, Result) and response.is_err:
                outcome = "failure"
                error_type = response.error.type.name.title().replace("_", "")
            return response
        except asyncio.CancelledError:
            outcome = error_type = "cancelled"
            raise
        except Exception:
            outcome = error_type = "exception"
            raise
        finally:
            self._metrics.record(
                type(request).__name__,
                self._kind,
                outcome,
                error_type,
                (perf_counter() - started) * 1000,
            )
