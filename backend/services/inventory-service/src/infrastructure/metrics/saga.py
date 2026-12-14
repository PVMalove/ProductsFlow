"""Prometheus metrics for Inventory reservation commands and expiry."""

from prometheus_client import CollectorRegistry, Counter, Histogram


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
        if lines is not None:
            self._lines.labels(kind, outcome).observe(lines)

    def observe_expiry(self, released_lines: int) -> None:
        self._expired.inc()
        self._released.inc(released_lines)
