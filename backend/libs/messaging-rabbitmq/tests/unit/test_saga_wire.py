import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from aio_pika import Message
from aio_pika.abc import AbstractIncomingMessage
from kernel_platform.command_envelope import Command
from order_contracts import saga as routes
from order_contracts.masstransit import decode_envelope
from order_contracts.saga_messages import (
    CaptureReconciliationOutcome,
    OrderCaptureReconciled,
    OrderInventoryCommand,
    OrderInventoryReleased,
)
from persistence_postgres.outbox.models import OutboxMessage

from messaging_rabbitmq.commands import build_command_message
from messaging_rabbitmq.saga import (
    build_saga_command,
    build_saga_reply,
    decode_saga_command,
    decode_saga_reply,
)


def _incoming(message: Message) -> AbstractIncomingMessage:
    return cast(
        AbstractIncomingMessage,
        SimpleNamespace(
            message_id=message.message_id,
            type=message.type,
            content_type=message.content_type,
            body=message.body,
        ),
    )


def test_inventory_command_preserves_lines_and_switches_without_changing_claim_id() -> (
    None
):
    product, order, command_id = uuid4(), uuid4(), uuid4()
    command = Command(
        command_id=command_id,
        command_type=routes.RESERVE_COMMAND_TYPE,
        causation_id=uuid4(),
        correlation_id=str(order),
        payload={
            "order_id": str(order),
            "lines": [
                {"product_id": str(product), "quantity": 2, "unit_price_kopecks": 123}
            ],
        },
    )
    encoded = build_saga_command(command, {})
    decoded = decode_envelope(encoded.body, content_type=encoded.content_type or "")
    assert isinstance(decoded.message, OrderInventoryCommand)
    assert (
        decoded.message.lines is not None
        and decoded.message.lines[0].unit_price_kopecks == 123
    )
    for wire in (encoded, build_command_message(command)):
        result = decode_saga_command(
            _incoming(wire), expected_type=routes.RESERVE_COMMAND_TYPE
        )
        assert (result.command_id, result.causation_id) == (
            command_id,
            command.causation_id,
        )
    with pytest.raises(ValueError, match="does not belong"):
        decode_saga_command(
            _incoming(encoded), expected_type=routes.RELEASE_COMMAND_TYPE
        )


@pytest.mark.parametrize(
    "event_type",
    [
        routes.AUTHORIZED_EVENT_TYPE,
        routes.DECLINED_EVENT_TYPE,
        routes.AUTHORIZATION_TIMED_OUT_EVENT_TYPE,
        routes.CAPTURED_EVENT_TYPE,
        routes.CAPTURE_UNKNOWN_EVENT_TYPE,
        routes.CAPTURE_NOT_FOUND_EVENT_TYPE,
        routes.VOIDED_EVENT_TYPE,
    ],
)
def test_payment_result_round_trips_original_outbox_identity(event_type: str) -> None:
    auth, order, cause = uuid4(), uuid4(), uuid4()
    payload = {
        "authorization_id": str(auth),
        "correlation_id": str(order),
        "causation_id": str(cause),
    }
    row = OutboxMessage(
        id=7,
        aggregate_type="PaymentAuthorization",
        aggregate_id=auth,
        event_type=event_type,
        occurred_at=datetime.now(UTC),
        payload=payload,
    )
    wire = build_saga_reply(row, headers={})
    assert wire.message_id == build_saga_reply(row, headers={}).message_id
    result = decode_saga_reply(_incoming(wire), source="payment")
    assert (result.event_type, result.message_id, json.loads(result.body)) == (
        event_type,
        row.id,
        payload,
    )


def test_expired_inventory_release_keeps_the_reason_and_compensation_version() -> None:
    order = uuid4()
    row = OutboxMessage(
        id=3,
        aggregate_type="Reservation",
        aggregate_id=order,
        event_type=routes.RELEASED_EVENT_TYPE,
        occurred_at=datetime.now(UTC),
        payload={
            "order_id": str(order),
            "reason": "expired",
            "compensation_version": 2,
        },
    )
    wire = build_saga_reply(row, headers={})
    envelope = decode_envelope(wire.body, content_type=wire.content_type or "")
    assert envelope.message == OrderInventoryReleased(order, 2)
    result = decode_saga_reply(_incoming(wire), source="inventory")
    assert json.loads(result.body)["reason"] == "expired"


def test_capture_confirmed_by_lookup_uses_the_reconciliation_contract() -> None:
    auth, order, cause = uuid4(), uuid4(), uuid4()
    row = OutboxMessage(
        id=11,
        aggregate_type="PaymentAuthorization",
        aggregate_id=auth,
        event_type=routes.CAPTURED_EVENT_TYPE,
        occurred_at=datetime.now(UTC),
        payload={
            "authorization_id": str(auth),
            "correlation_id": str(order),
            "causation_id": str(cause),
            "reconciled": True,
        },
    )
    wire = build_saga_reply(row, headers={})
    envelope = decode_envelope(wire.body, content_type=wire.content_type or "")
    assert envelope.message == OrderCaptureReconciled(
        order, auth, CaptureReconciliationOutcome.CAPTURED
    )
    result = decode_saga_reply(_incoming(wire), source="payment")
    assert result.event_type == routes.CAPTURED_EVENT_TYPE
    assert json.loads(result.body)["causation_id"] == str(cause)
