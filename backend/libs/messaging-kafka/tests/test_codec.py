from datetime import UTC, datetime
from uuid import UUID, uuid4

from messaging_kafka.codec import (
    KafkaEnvelope,
    dead_letter_topic,
    deterministic_outbox_event_id,
    encode,
    encode_dead_letter,
    try_decode,
)


def test_round_trip_accepts_legacy_order_header_and_preserves_trace() -> None:
    envelope = KafkaEnvelope(
        uuid4(),
        "order.completed.v1",
        str(uuid4()),
        "{}",
        datetime(2026, 12, 11, tzinfo=UTC),
        "trace",
    )
    encoded = encode(envelope, aggregate_id_header="order-id")
    assert dict(encoded.headers)["order-id"] == envelope.partition_key.encode()
    assert try_decode(
        encoded.key,
        encoded.value,
        encoded.headers,
        encoded.timestamp_ms,
        aggregate_id_header="order-id",
    ) == (envelope, None)


def test_poison_payload_has_a_stable_reason() -> None:
    assert try_decode(None, b"", (), None) == (None, "empty_payload")
    assert try_decode(None, b"{}", (), None) == (None, "invalid_event_id_header")
    assert dead_letter_topic(dead_letter_topic("sales")) == "sales.dlq.v1"


def test_csharp_outbox_id_and_dead_letter_wire_headers() -> None:
    event_id = deterministic_outbox_event_id(17, UUID(int=1), "order.completed.v1")
    assert event_id == UUID("4b293e71-218f-f3d6-8574-8c15b72fdfaa")
    dead_letter = encode_dead_letter("sales", None, b"raw", "invalid_sales_event")
    assert dead_letter.key == b"unknown"
    assert dead_letter.value == b"raw"
    assert dict(dead_letter.headers) == {
        "dlq-source-topic": b"sales",
        "dlq-reason": b"invalid_sales_event",
    }
