import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

from aiokafka.errors import KafkaError
from kernel_platform.outbox.records import OutboxRecord

from messaging_kafka.codec import deterministic_outbox_event_id, try_decode
from messaging_kafka.outbox import KafkaOutboxTransport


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
