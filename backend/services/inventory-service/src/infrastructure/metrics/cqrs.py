"""Observe Inventory commands and queries without adding dependencies to the core."""

import asyncio
from collections.abc import Awaitable
from time import perf_counter
from typing import Literal, Protocol

from kernel_domain.result import Result
from opentelemetry.metrics import get_meter

type OperationKind = Literal["command", "query"]

_meter = get_meter("ProductsFlow.Inventory.Application", "1.0.0")
_requests = _meter.create_counter("inventory.cqrs.requests", unit="{request}")
_duration = _meter.create_histogram("inventory.cqrs.duration_ms", unit="ms")


async def observe[T](name: str, kind: OperationKind, operation: Awaitable[T]) -> T:
    started = perf_counter()
    outcome, error_type = "success", "none"
    try:
        result = await operation
        if isinstance(result, Result) and result.is_err:
            outcome = "failure"
            error_type = result.error.type.name.title().replace("_", "")
        elif kind == "query" and result is None:
            outcome, error_type = "failure", "NotFound"
        return result
    except asyncio.CancelledError:
        outcome = error_type = "cancelled"
        raise
    except Exception:
        outcome = error_type = "exception"
        raise
    finally:
        tags = {
            "handler": name,
            "kind": kind,
            "outcome": outcome,
            "error_type": error_type,
        }
        _requests.add(1, tags)
        _duration.record((perf_counter() - started) * 1_000, tags)


class Handler[Request, Response](Protocol):
    async def execute(self, request: Request, /) -> Response: ...


class ObservedHandler[Request, Response]:
    def __init__(
        self,
        handler: Handler[Request, Response],
        name: str,
        kind: OperationKind,
    ) -> None:
        self._handler = handler
        self._name = name
        self._kind = kind

    async def execute(self, request: Request, /) -> Response:
        return await observe(self._name, self._kind, self._handler.execute(request))
