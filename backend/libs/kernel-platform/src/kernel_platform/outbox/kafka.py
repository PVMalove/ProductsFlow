import asyncio
import json
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid5

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from kernel_platform.outbox.models import OutboxMessage
from kernel_platform.outbox.trace_context import (
    extract_trace_context,
    inject_trace_context,
)

ORDER_EVENTS_TOPIC = "productsflow.order.events.v1"
ORDER_COMPLETED = "order.completed.v1"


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

    async def __call__(self, row: OutboxMessage, timeout_seconds: float) -> None:
        if row.event_type != ORDER_COMPLETED:
            return
        order_id = str(row.aggregate_id)
        event_id = uuid5(NAMESPACE_URL, f"productsflow:order.completed.v1:{order_id}")
        tracer = trace.get_tracer(__name__)
        with tracer.start_as_current_span(
            "publish_order_event",
            context=extract_trace_context(row.trace_context),
            kind=SpanKind.PRODUCER,
        ):
            headers = {
                "event-id": str(event_id),
                "event-type": row.event_type,
                "order-id": order_id,
                "schema-version": "1",
                "content-type": "application/json",
                **inject_trace_context(),
            }
            try:
                async with asyncio.timeout(timeout_seconds):
                    await self._producer.send_and_wait(
                        self._topic,
                        json.dumps(row.payload).encode(),
                        key=order_id.encode(),
                        timestamp_ms=int(row.occurred_at.timestamp() * 1000),
                        headers=[
                            (name, value.encode()) for name, value in headers.items()
                        ],
                    )
            except KafkaError:
                raise ConnectionError("Order Kafka publication failed") from None
