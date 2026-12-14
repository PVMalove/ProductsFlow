"""OpenTelemetry instruments shared by the Order Kafka hosts."""

from collections.abc import Awaitable, Callable
from time import perf_counter

from messaging_kafka.outbox import ORDER_COMPLETED
from opentelemetry.metrics import get_meter
from persistence_postgres.outbox.models import OutboxMessage

_meter = get_meter("ProductsFlow.Order.Kafka", "1.0.0")
_produced = _meter.create_counter("order.kafka.produced", unit="{message}")
_produce_duration = _meter.create_histogram(
    "order.kafka.produce_duration_ms", unit="ms"
)
_consumed = _meter.create_counter("order.kafka.consumed", unit="{message}")
_dead_lettered = _meter.create_counter("order.kafka.dlq_routed", unit="{message}")


def observe_publish(
    send: Callable[[OutboxMessage, float, bool], Awaitable[None]],
    topic: str,
) -> Callable[[OutboxMessage, float, bool], Awaitable[None]]:
    async def publish(message: OutboxMessage, timeout: float, old_id: bool) -> None:
        started = perf_counter()
        outcome = "failure"
        try:
            await send(message, timeout, old_id)
            outcome = "success"
        finally:
            tags = {"topic": topic, "event_type": ORDER_COMPLETED, "outcome": outcome}
            _produced.add(1, tags)
            _produce_duration.record((perf_counter() - started) * 1000, tags)

    return publish


def record_reply(topic: str, event_type: str, outcome: str) -> None:
    _consumed.add(1, {"topic": topic, "event_type": event_type, "outcome": outcome})


def record_dead_letter(topic: str, reason: str) -> None:
    _dead_lettered.add(1, {"source_topic": topic, "reason": reason})
