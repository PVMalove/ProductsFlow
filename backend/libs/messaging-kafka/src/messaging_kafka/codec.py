"""Transport-independent Kafka envelope and canonical header codec."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID

EVENT_ID = "event-id"
EVENT_TYPE = "event-type"
AGGREGATE_ID = "aggregate-id"
SCHEMA_VERSION = "schema-version"
CONTENT_TYPE = "content-type"
TRACE_PARENT = "traceparent"
DEAD_LETTER_REASON = "dlq-reason"
SOURCE_TOPIC = "dlq-source-topic"
DEAD_LETTER_SUFFIX = ".dlq.v1"
_JSON_TYPE = b"application/json"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class KafkaEnvelope:
    event_id: UUID
    event_type: str
    partition_key: str
    payload_json: str
    occurred_at: datetime
    trace_context: str | None = None


@dataclass(frozen=True)
class KafkaMessage:
    key: bytes | None
    value: bytes
    headers: tuple[tuple[str, bytes], ...]
    timestamp_ms: int | None = None


def encode(
    envelope: KafkaEnvelope,
    *,
    schema_version: int = 1,
    aggregate_id_header: str = AGGREGATE_ID,
    trace_headers: Mapping[str, str] | None = None,
) -> KafkaMessage:
    if not envelope.event_id.int:
        raise ValueError("Event ID must be nonempty")
    if not all(
        item.strip()
        for item in (
            envelope.event_type,
            envelope.partition_key,
            envelope.payload_json,
            aggregate_id_header,
        )
    ):
        raise ValueError(
            "Event type, partition key, payload and aggregate header are required"
        )
    if envelope.occurred_at.utcoffset() is None or schema_version < 1:
        raise ValueError("A time zone and positive schema version are required")
    key = envelope.partition_key.encode()
    headers = [
        (EVENT_ID, str(envelope.event_id).encode()),
        (EVENT_TYPE, envelope.event_type.encode()),
        (aggregate_id_header, key),
        (SCHEMA_VERSION, str(schema_version).encode()),
        (CONTENT_TYPE, _JSON_TYPE),
    ]
    extra = {
        key: value
        for key, value in (trace_headers or {}).items()
        if key in {TRACE_PARENT, "tracestate"}
    }
    if envelope.trace_context and envelope.trace_context.strip():
        extra.setdefault(TRACE_PARENT, envelope.trace_context)
    headers.extend((name, value.encode()) for name, value in extra.items())
    return KafkaMessage(
        key,
        envelope.payload_json.encode(),
        tuple(headers),
        int(envelope.occurred_at.timestamp() * 1000),
    )


def try_decode(
    key: bytes | None,
    value: bytes | None,
    headers: Sequence[tuple[str, bytes | None]],
    timestamp_ms: int | None,
    *,
    aggregate_id_header: str = AGGREGATE_ID,
) -> tuple[KafkaEnvelope | None, str | None]:
    if not value:
        return None, "empty_payload"
    fields = dict(headers)
    try:
        event_id = UUID((fields.get(EVENT_ID) or b"").decode())
    except ValueError:
        return None, "invalid_event_id_header"
    if not event_id.int:
        return None, "invalid_event_id_header"
    try:
        event_type = (fields.get(EVENT_TYPE) or b"").decode()
        partition_key = (fields.get(aggregate_id_header) or key or b"").decode()
        trace_context = (fields.get(TRACE_PARENT) or b"").decode() or None
    except UnicodeDecodeError:
        return None, "invalid_utf8_header"
    if not event_type.strip():
        return None, "missing_event_type_header"
    if not partition_key.strip():
        return None, "missing_partition_key"
    try:
        payload = value.decode()
    except UnicodeDecodeError:
        return None, "invalid_utf8_payload"
    try:
        occurred_at = _EPOCH + timedelta(milliseconds=timestamp_ms or 0)
    except OverflowError:
        return None, "invalid_timestamp"
    return KafkaEnvelope(
        event_id, event_type, partition_key, payload, occurred_at, trace_context
    ), None


def dead_letter_topic(source: str) -> str:
    if not source.strip():
        raise ValueError("A source topic is required")
    return (
        source if source.endswith(DEAD_LETTER_SUFFIX) else source + DEAD_LETTER_SUFFIX
    )


def encode_dead_letter(
    source_topic: str,
    partition_key: bytes | None,
    raw_payload: bytes,
    reason: str,
) -> KafkaMessage:
    if not source_topic.strip() or not reason.strip():
        raise ValueError("Source topic and dead-letter reason are required")
    return KafkaMessage(
        partition_key if partition_key and partition_key.strip() else b"unknown",
        raw_payload,
        (
            (SOURCE_TOPIC, source_topic.encode()),
            (DEAD_LETTER_REASON, reason.encode()),
        ),
    )


def deterministic_outbox_event_id(
    row_id: int, aggregate_id: UUID, event_type: str
) -> UUID:
    """Keep .NET Guid's field order when constructing a UUID from the digest."""
    material = f"{row_id}:{aggregate_id}:{event_type}".encode()
    return UUID(bytes_le=sha256(material).digest()[:16])
