"""Service-specific telemetry for Kafka publication and projection."""

from time import perf_counter

from kernel_platform.outbox.publisher import OutboxTransport
from kernel_platform.outbox.records import OutboxRecord
from opentelemetry.metrics import get_meter

from contracts.stock_events import STOCK_UPDATED
from core.domain.events.inventory_event_type import InventoryEventType

_meter = get_meter("ProductsFlow.Inventory.Kafka", "1.0.0")
_produced = _meter.create_counter("inventory.kafka.produced", unit="{message}")
_duration = _meter.create_histogram("inventory.kafka.produce_duration_ms", unit="ms")
_consumed = _meter.create_counter("inventory.kafka.consumed", unit="{message}")
_dead_lettered = _meter.create_counter("inventory.kafka.dlq_routed", unit="{message}")

_events = frozenset(
    {STOCK_UPDATED, "inventory.reservation_snapshot.v1"}
    | {event.wire_name for event in InventoryEventType}
)


class ObservedKafkaTransport:
    def __init__(self, transport: OutboxTransport, topic: str) -> None:
        self._transport = transport
        self._topic = topic

    async def publish(self, record: OutboxRecord) -> bool:
        started = perf_counter()
        outcome = "failure"
        try:
            confirmed = await self._transport.publish(record)
            if confirmed:
                outcome = "success"
            return confirmed
        finally:
            tags = {
                "topic": self._topic,
                "event_type": record.event_type
                if record.event_type in _events
                else "other",
                "outcome": outcome,
            }
            _produced.add(1, tags)
            _duration.record((perf_counter() - started) * 1000, tags)


def record_consumed(topic: str, event_type: str, outcome: str) -> None:
    _consumed.add(
        1,
        {
            "topic": topic,
            "event_type": event_type if event_type in _events else "other",
            "outcome": outcome,
        },
    )


def record_dead_letter(topic: str, reason: str) -> None:
    _dead_lettered.add(1, {"source_topic": topic, "reason": reason})
