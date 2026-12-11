import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

from order_contracts.masstransit import (
    MASS_TRANSIT_JSON,
    MassTransitEnvelope,
    SagaMessage,
    decode_envelope,
    encode_envelope,
)
from order_contracts.saga_messages import (
    CancelOrderSaga,
    CaptureReconciliationOutcome,
    OrderCaptureReconciled,
    OrderInventoryAllocated,
    OrderInventoryCommand,
    OrderInventoryReleased,
    OrderInventoryReserved,
    OrderPaymentAuthorized,
    OrderPaymentCaptured,
    OrderPaymentVoided,
    OrderSagaCommand,
    OrderSagaCommandKind,
    OrderSagaFinished,
    OrderSagaLine,
    OrderSagaTimeout,
    StartOrderSaga,
)

_ORDER = UUID("003bc2d7-2c8f-4925-9080-faba35c3c2b1")
_PRODUCT = UUID("92a03343-e5a2-41c3-b25c-b0f852685a8a")
_MESSAGE = UUID("9d0225e7-66d2-46a7-b021-4c66adce2451")
_AUTH = UUID(int=7)
_LINE = OrderSagaLine(_PRODUCT, 2, 1_299)


@pytest.mark.parametrize(
    "message",
    [
        StartOrderSaga(_ORDER, (_LINE,), "test-secret"),
        CancelOrderSaga(_ORDER),
        OrderSagaTimeout(_ORDER, _MESSAGE),
        OrderSagaFinished(_ORDER, True, None),
        OrderSagaCommand(
            _ORDER,
            OrderSagaCommandKind.AUTHORIZE_PAYMENT,
            None,
            1_299,
            "test-secret",
            None,
        ),
        OrderInventoryCommand(_ORDER, OrderSagaCommandKind.RELEASE_INVENTORY, None, 2),
        OrderInventoryReserved(_ORDER, (_PRODUCT,)),
        OrderInventoryAllocated(_ORDER),
        OrderInventoryReleased(_ORDER, 2),
        OrderPaymentAuthorized(_ORDER, None),
        OrderPaymentCaptured(_ORDER, _AUTH),
        OrderPaymentVoided(_ORDER, _AUTH),
        OrderCaptureReconciled(_ORDER, _AUTH, CaptureReconciliationOutcome.UNKNOWN),
    ],
)
def test_round_trips_every_saga_contract(message: SagaMessage) -> None:
    envelope = MassTransitEnvelope(
        _MESSAGE,
        message,
        correlation_id=_ORDER,
        request_id=UUID(int=3),
        sent_time=datetime(2026, 1, 1, tzinfo=UTC),
        headers={"Application-Header": "unchanged"},
        host={"machineName": "test"},
    )
    body = encode_envelope(envelope)
    assert decode_envelope(body, content_type=MASS_TRANSIT_JSON) == envelope


def test_reads_dotnet_wire_names_and_derives_idempotency_from_the_payload() -> None:
    urn = "urn:message:ProductsFlow.Order.Contracts.Sagas:OrderInventoryCommand"
    body = {
        "messageId": str(_MESSAGE),
        "correlationId": str(_ORDER),
        "messageType": [urn],
        "message": {
            "correlationId": str(_ORDER),
            "kind": 0,
            "lines": [
                {"productId": str(_PRODUCT), "quantity": 2, "unitPriceKopecks": 1299}
            ],
            "compensationVersion": 0,
            "idempotencyKey": f"{_ORDER.hex}:ReserveInventory:0",
        },
        "sentTime": "2026-12-11T13:35:59.374014Z",
        "headers": {"traceparent": "trace"},
    }
    envelope = decode_envelope(
        json.dumps(body).encode(), content_type=f"{MASS_TRANSIT_JSON}; charset=utf-8"
    )
    assert envelope.message == OrderInventoryCommand(
        _ORDER, OrderSagaCommandKind.RESERVE_INVENTORY, (_LINE,)
    )
    encoded = json.loads(encode_envelope(envelope))
    assert encoded["messageType"] == [urn]
    assert encoded["message"] == body["message"]
    assert encoded["headers"] == body["headers"]


def test_validates_type_and_broker_content_type() -> None:
    raw = json.loads(
        encode_envelope(MassTransitEnvelope(_MESSAGE, CancelOrderSaga(_ORDER)))
    )
    raw["messageType"].append(
        "urn:message:ProductsFlow.Order.Contracts.Sagas:OrderSagaTimeout"
    )
    with pytest.raises(ValueError, match="identify one"):
        decode_envelope(json.dumps(raw).encode(), content_type=MASS_TRANSIT_JSON)
    with pytest.raises(ValueError, match="content type"):
        decode_envelope(b"{}", content_type="application/json")


def test_invalid_payload_does_not_expose_the_payment_token() -> None:
    token = "test-payment-token"
    raw = json.loads(
        encode_envelope(
            MassTransitEnvelope(_MESSAGE, StartOrderSaga(_ORDER, (), token))
        )
    )
    del raw["message"]["lines"]
    with pytest.raises(ValueError, match="saga payload") as exc:
        decode_envelope(json.dumps(raw).encode(), content_type=MASS_TRANSIT_JSON)
    assert token not in str(exc.value)
    assert exc.value.__suppress_context__
