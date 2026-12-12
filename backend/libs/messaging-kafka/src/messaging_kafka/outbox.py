import asyncio
import json
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid5

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError
from kernel_platform.outbox.records import OutboxRecord
from observability_core.trace_context import (
    extract_trace_context,
    inject_trace_context,
)
from opentelemetry import trace
from opentelemetry.trace import SpanKind
from persistence_postgres.outbox.models import OutboxMessage

from messaging_kafka.codec import KafkaEnvelope, deterministic_outbox_event_id, encode

ORDER_EVENTS_TOPIC = "productsflow.order.events.v1"
ORDER_COMPLETED = "order.completed.v1"
_TRACER = trace.get_tracer("ProductsFlow.Messaging.Kafka", "1.0.0")


class BrokerOptions(TypedDict):
    bootstrap_servers: str
    security_protocol: str
    ssl_context: ssl.SSLContext | None


def kafka_broker(
    servers: str, ca_file: str, *, production: bool, allow_plaintext: bool
) -> BrokerOptions:
    if production and allow_plaintext:
        raise ValueError("Kafka requires TLS in production")
    return {
        "bootstrap_servers": servers,
        "security_protocol": "PLAINTEXT" if allow_plaintext else "SSL",
        "ssl_context": None
        if allow_plaintext
        else ssl.create_default_context(cafile=ca_file or None),
    }


@asynccontextmanager
async def open_producer(broker: BrokerOptions) -> AsyncIterator[AIOKafkaProducer]:
    producer = AIOKafkaProducer(**broker, enable_idempotence=True)
    try:
        try:
            await producer.start()
        except KafkaError:
            raise ConnectionError("Kafka producer startup failed") from None
        yield producer
    finally:
        await producer.stop()


class OrderKafkaDelivery:
    def __init__(self, producer: AIOKafkaProducer, topic: str) -> None:
        self._producer = producer
        self._topic = topic

    async def __call__(
        self, row: OutboxMessage, timeout_seconds: float, legacy_event_id: bool = False
    ) -> None:
        if row.event_type != ORDER_COMPLETED:
            return
        order_id = str(row.aggregate_id)
        event_id = (
            uuid5(NAMESPACE_URL, f"productsflow:order.completed.v1:{order_id}")
            if legacy_event_id
            else deterministic_outbox_event_id(row.id, row.aggregate_id, row.event_type)
        )
        with _TRACER.start_as_current_span(
            "publish_order_event",
            context=extract_trace_context(row.trace_context),
            kind=SpanKind.PRODUCER,
            attributes={"messaging.system": "kafka"},
        ):
            encoded = encode(
                KafkaEnvelope(
                    event_id,
                    row.event_type,
                    order_id,
                    json.dumps(row.payload),
                    row.occurred_at,
                ),
                aggregate_id_header="order-id",
                trace_headers=inject_trace_context(),
            )
            try:
                async with asyncio.timeout(timeout_seconds):
                    await self._producer.send_and_wait(
                        self._topic,
                        encoded.value,
                        key=encoded.key,
                        timestamp_ms=encoded.timestamp_ms,
                        headers=list(encoded.headers),
                    )
            except KafkaError:
                raise ConnectionError("Order Kafka publication failed") from None


class KafkaOutboxTransport:
    """Publish a row with the ProductsFlow Kafka headers and stable outbox ID."""

    def __init__(self, producer: AIOKafkaProducer, topic: str) -> None:
        self._producer = producer
        self._topic = topic

    async def publish(self, record: OutboxRecord) -> bool:
        partition_key = str(record.aggregate_id)
        with _TRACER.start_as_current_span(
            "publish_outbox_event",
            context=extract_trace_context(record.trace_context),
            kind=SpanKind.PRODUCER,
            attributes={
                "messaging.system": "kafka",
                "messaging.destination.name": self._topic,
            },
        ):
            payload = dict(record.payload)
            payload.setdefault("outbox_id", record.id)
            wire = encode(
                KafkaEnvelope(
                    deterministic_outbox_event_id(
                        record.id, record.aggregate_id, record.event_type
                    ),
                    record.event_type,
                    partition_key,
                    json.dumps(payload, allow_nan=False),
                    record.occurred_at,
                ),
                trace_headers=inject_trace_context(),
            )
            try:
                await self._producer.send_and_wait(
                    self._topic,
                    wire.value,
                    key=wire.key,
                    timestamp_ms=wire.timestamp_ms,
                    headers=list(wire.headers),
                )
            except KafkaError:
                return False
        return True
