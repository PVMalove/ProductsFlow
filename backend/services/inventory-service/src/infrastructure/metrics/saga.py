"""Prometheus metrics for Inventory reservation commands and expiry."""

from opentelemetry.metrics import get_meter
from prometheus_client import CollectorRegistry, Counter, Histogram

_meter = get_meter("ProductsFlow.Inventory.Sagas", "1.0.0")
_commands = _meter.create_counter("inventory.saga.commands", unit="{command}")
_duration = _meter.create_histogram("inventory.saga.command_duration_ms", unit="ms")
_lines = _meter.create_histogram("inventory.saga.command_lines", unit="{line}")
_expired = _meter.create_counter(
    "inventory.ttl_sweep.expired_reservations", unit="{reservation}"
)
_released = _meter.create_counter("inventory.ttl_sweep.released_lines", unit="{line}")


class InventorySagaMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        labels = ("kind", "outcome")
        self._commands = Counter(
            "inventory_saga_commands",
            "Inventory reservation commands that reached the saga handler.",
            labels,
            registry=self.registry,
        )
        self._duration = Histogram(
            "inventory_saga_command_duration_ms",
            "Inventory reservation handler duration in milliseconds.",
            labels,
            registry=self.registry,
            buckets=(1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000),
        )
        self._lines = Histogram(
            "inventory_saga_command_lines",
            "Product lines in Inventory reserve commands.",
            labels,
            registry=self.registry,
            buckets=(0, 1, 2, 5, 10, 20, 50, 100, 250, 500),
        )
        self._expired = Counter(
            "inventory_ttl_sweep_expired_reservations",
            "Committed expiry transitions in the Inventory TTL sweep.",
            registry=self.registry,
        )
        self._released = Counter(
            "inventory_ttl_sweep_released_lines",
            "Product lines returned to stock by committed TTL sweep transactions.",
            registry=self.registry,
        )

    def observe_command(
        self, kind: str, outcome: str, elapsed_ms: float, lines: int | None
    ) -> None:
        self._commands.labels(kind, outcome).inc()
        self._duration.labels(kind, outcome).observe(elapsed_ms)
        tags = {"kind": kind, "outcome": outcome}
        _commands.add(1, tags)
        _duration.record(elapsed_ms, tags)
        if lines is not None:
            _lines.record(lines, tags)
            self._lines.labels(kind, outcome).observe(lines)

    def observe_expiry(self, released_lines: int) -> None:
        self._expired.inc()
        self._released.inc(released_lines)
        _expired.add(1)
        if released_lines:
            _released.add(released_lines)
