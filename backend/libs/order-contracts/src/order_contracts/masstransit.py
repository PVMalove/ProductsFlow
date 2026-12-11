"""MassTransit 8 JSON envelopes for the ProductsFlow order saga."""

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from order_contracts.saga_messages import (
    CancelOrderSaga,
    OrderCaptureReconciled,
    OrderInventoryAllocated,
    OrderInventoryCommand,
    OrderInventoryReleased,
    OrderInventoryReserved,
    OrderPaymentAuthorized,
    OrderPaymentCaptured,
    OrderPaymentVoided,
    OrderSagaCommand,
    OrderSagaFinished,
    OrderSagaTimeout,
    StartOrderSaga,
)

MASS_TRANSIT_JSON = "application/vnd.masstransit+json"
_SAGA_NAMESPACE = "ProductsFlow.Order.Contracts.Sagas"

type SagaMessage = (
    StartOrderSaga
    | CancelOrderSaga
    | OrderSagaTimeout
    | OrderSagaFinished
    | OrderSagaCommand
    | OrderInventoryCommand
    | OrderInventoryReserved
    | OrderInventoryAllocated
    | OrderInventoryReleased
    | OrderPaymentAuthorized
    | OrderPaymentCaptured
    | OrderPaymentVoided
    | OrderCaptureReconciled
)

_MESSAGE_TYPES: tuple[type[SagaMessage], ...] = (
    StartOrderSaga,
    CancelOrderSaga,
    OrderSagaTimeout,
    OrderSagaFinished,
    OrderSagaCommand,
    OrderInventoryCommand,
    OrderInventoryReserved,
    OrderInventoryAllocated,
    OrderInventoryReleased,
    OrderPaymentAuthorized,
    OrderPaymentCaptured,
    OrderPaymentVoided,
    OrderCaptureReconciled,
)

_TYPE_URNS = {
    kind: f"urn:message:{_SAGA_NAMESPACE}:{kind.__name__}" for kind in _MESSAGE_TYPES
}
_DECODERS: dict[str, TypeAdapter[SagaMessage]] = {
    urn: TypeAdapter(kind) for kind, urn in _TYPE_URNS.items()
}
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@dataclass(frozen=True, slots=True)
class MassTransitEnvelope:
    message_id: UUID
    message: SagaMessage
    correlation_id: UUID | None = None
    request_id: UUID | None = None
    conversation_id: UUID | None = None
    initiator_id: UUID | None = None
    source_address: str | None = None
    destination_address: str | None = None
    response_address: str | None = None
    fault_address: str | None = None
    expiration_time: datetime | None = None
    sent_time: datetime | None = None
    headers: dict[str, object] = field(default_factory=dict, repr=False)
    host: dict[str, object] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.message_id.int == 0:
            raise ValueError("A nonempty MassTransit message ID is required")
        for timestamp in (self.expiration_time, self.sent_time):
            if timestamp is not None and timestamp.utcoffset() is None:
                raise ValueError("MassTransit timestamps must include a timezone")


@dataclass(frozen=True, slots=True)
class _IncomingEnvelope:
    message_id: UUID
    message_type: tuple[str, ...]
    message: dict[str, object]
    correlation_id: UUID | None = None
    request_id: UUID | None = None
    conversation_id: UUID | None = None
    initiator_id: UUID | None = None
    source_address: str | None = None
    destination_address: str | None = None
    response_address: str | None = None
    fault_address: str | None = None
    expiration_time: datetime | None = None
    sent_time: datetime | None = None
    headers: dict[str, object] | None = None
    host: dict[str, object] | None = None


_ENVELOPE_ADAPTER = TypeAdapter(_IncomingEnvelope)


def _camel_case(field_name: str) -> str:
    first, *rest = field_name.split("_")
    return first + "".join(word.capitalize() for word in rest)


def _encode_fields(value: object) -> object:
    if isinstance(value, dict):
        return {_camel_case(key): _encode_fields(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_encode_fields(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _decode_fields(value: object) -> object:
    if isinstance(value, dict):
        return {
            _CAMEL_BOUNDARY.sub("_", key).lower(): _decode_fields(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_decode_fields(item) for item in value]
    return value


def encode_envelope(envelope: MassTransitEnvelope) -> bytes:
    urn = _TYPE_URNS.get(type(envelope.message))
    if urn is None:
        raise ValueError("Unsupported ProductsFlow saga message")
    raw = asdict(envelope)
    headers = raw.pop("headers")
    host = raw.pop("host")
    payload = raw["message"]
    if isinstance(envelope.message, (OrderInventoryCommand, OrderSagaCommand)):
        payload["idempotency_key"] = envelope.message.idempotency_key
    raw["message_type"] = (urn,)
    encoded = _encode_fields(raw)
    assert isinstance(encoded, dict)
    encoded["headers"] = headers
    encoded["host"] = host
    return json.dumps(encoded, allow_nan=False, separators=(",", ":")).encode()


def decode_envelope(body: bytes, *, content_type: str) -> MassTransitEnvelope:
    if content_type.partition(";")[0].strip().lower() != MASS_TRANSIT_JSON:
        raise ValueError("Unsupported MassTransit content type")
    raw = json.loads(body)
    if not isinstance(raw, dict):
        raise ValueError("A MassTransit envelope must be a JSON object")
    headers = raw.pop("headers", None)
    host = raw.pop("host", None)
    normalized = _decode_fields(raw)
    assert isinstance(normalized, dict)
    normalized["headers"] = headers
    normalized["host"] = host
    try:
        envelope = _ENVELOPE_ADAPTER.validate_python(normalized)
    except ValidationError:
        raise ValueError("Invalid MassTransit envelope metadata") from None
    known = set(envelope.message_type) & _DECODERS.keys()
    if len(known) != 1:
        raise ValueError("The envelope must identify one ProductsFlow saga message")
    decoder = _DECODERS[known.pop()]
    try:
        message = decoder.validate_python(envelope.message)
    except ValidationError:
        raise ValueError("Invalid MassTransit saga payload") from None
    return MassTransitEnvelope(
        message_id=envelope.message_id,
        message=message,
        correlation_id=envelope.correlation_id,
        request_id=envelope.request_id,
        conversation_id=envelope.conversation_id,
        initiator_id=envelope.initiator_id,
        source_address=envelope.source_address,
        destination_address=envelope.destination_address,
        response_address=envelope.response_address,
        fault_address=envelope.fault_address,
        expiration_time=envelope.expiration_time,
        sent_time=envelope.sent_time,
        headers=envelope.headers or {},
        host=envelope.host,
    )
