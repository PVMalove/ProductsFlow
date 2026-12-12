import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from aiokafka.errors import KafkaError
from kernel_platform.outbox.records import OutboxRecord
from persistence_postgres.outbox.models import OutboxMessage

from messaging_kafka.codec import deterministic_outbox_event_id, try_decode
from messaging_kafka.outbox import (
    ORDER_COMPLETED,
    ORDER_EVENTS_TOPIC,
    KafkaOutboxTransport,
    OrderKafkaDelivery,
)


async def test_transport_keeps_inventory_wire_identity_on_retry() -> None:
    aggregate_id = uuid4()
    event_type = "inventory.adjusted.v1"
    record = OutboxRecord(
        id=42,
        aggregate_type="Inventory",
        aggregate_id=aggregate_id,
        event_type=event_type,
        payload={"quantity_after": 9, "reserved_after": 2},
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
        attempts=0,
        published_at=None,
        next_attempt_at=None,
    )
    producer = AsyncMock()
    producer.send_and_wait.side_effect = [KafkaError("unavailable"), None]
    transport = KafkaOutboxTransport(producer, "productsflow.inventory.events.v1")

    assert not await transport.publish(record)
    assert await transport.publish(record)
    sent = producer.send_and_wait.call_args_list
    assert sent[0] == sent[1]
    topic, payload = sent[0].args
    params = sent[0].kwargs
    envelope, error = try_decode(
        params["key"], payload, params["headers"], params["timestamp_ms"]
    )
    assert topic == "productsflow.inventory.events.v1"
    assert envelope is not None and error is None
    assert envelope.event_id == deterministic_outbox_event_id(
        42, aggregate_id, event_type
    )
    assert envelope.partition_key == str(aggregate_id)
    assert json.loads(envelope.payload_json) == {
        "quantity_after": 9,
        "reserved_after": 2,
        "outbox_id": 42,
    }


@pytest.mark.parametrize("legacy", [False, True])
async def test_order_transport_reuses_the_selected_event_id_after_failure(
    legacy: bool,
) -> None:
    order_id = UUID("454ec1ff-126d-42d5-a67e-c66b45d12ee1")
    row = OutboxMessage(
        id=42,
        aggregate_type="Order",
        aggregate_id=order_id,
        event_type=ORDER_COMPLETED,
        payload={"order_id": str(order_id)},
        occurred_at=datetime(2026, 12, 12, tzinfo=UTC),
    )
    producer = AsyncMock()
    producer.send_and_wait.side_effect = [KafkaError("unavailable"), None]
    transport = OrderKafkaDelivery(producer, ORDER_EVENTS_TOPIC)
    with pytest.raises(ConnectionError):
        await transport(row, 5, legacy)
    await transport(row, 5, legacy)
    first, retry = producer.send_and_wait.call_args_list
    assert first == retry
    assert first.args[0] == ORDER_EVENTS_TOPIC
    assert dict(first.kwargs["headers"])["order-id"] == str(order_id).encode()
    expected = (
        uuid5(NAMESPACE_URL, f"productsflow:{ORDER_COMPLETED}:{order_id}")
        if legacy
        else deterministic_outbox_event_id(row.id, order_id, ORDER_COMPLETED)
    )
    assert dict(first.kwargs["headers"])["event-id"] == str(expected).encode()
