"""MongoDB read-model instruments for the Inventory API and worker."""

from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter

from opentelemetry.metrics import get_meter

_meter = get_meter("ProductsFlow.Inventory.MongoDb", "1.0.0")
_operations = _meter.create_counter("inventory.mongo.operations", unit="{operation}")
_stale = _meter.create_counter("inventory.mongo.stale_skipped", unit="{event}")
_duplicates = _meter.create_counter(
    "inventory.mongo.duplicate_key_retries", unit="{retry}"
)
_duration = _meter.create_histogram("inventory.mongo.operation_duration_ms", unit="ms")
_lag = _meter.create_histogram("inventory.mongo.projection_lag_ms", unit="ms")


def record_operation(
    collection: str, operation: str, outcome: str, elapsed_ms: float | None = None
) -> None:
    tags = {"collection": collection, "operation": operation, "outcome": outcome}
    _operations.add(1, tags)
    if outcome == "stale_skipped":
        _stale.add(1, tags)
    elif outcome == "duplicate_key_retry":
        _duplicates.add(1, tags)
    if elapsed_ms is not None:
        _duration.record(elapsed_ms, tags)


@contextmanager
def observe_operation(collection: str, operation: str) -> Iterator[None]:
    started = perf_counter()
    outcome = "failure"
    try:
        yield
        outcome = "success"
    finally:
        record_operation(
            collection, operation, outcome, (perf_counter() - started) * 1000
        )


def record_lag(collection: str, elapsed_ms: float) -> None:
    _lag.record(max(0, elapsed_ms), {"collection": collection})
