"""MassTransit wire adapters for the existing ProductsFlow saga routes."""

import json
from dataclasses import dataclass
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from aio_pika import DeliveryMode, Message
from aio_pika.abc import AbstractIncomingMessage, HeadersType
from kernel_platform.command_envelope import Command
from order_contracts import saga as routes
from order_contracts.masstransit import (
    MASS_TRANSIT_JSON,
    MassTransitEnvelope,
    SagaMessage,
    decode_envelope,
    encode_envelope,
)
from order_contracts.saga_messages import (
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
    OrderSagaLine,
)

from messaging_rabbitmq.commands import command_from_message
from messaging_rabbitmq.outbox import OutboxRow, build_message

_COMMAND_KINDS = {
    routes.RESERVE_COMMAND_TYPE: OrderSagaCommandKind.RESERVE_INVENTORY,
    routes.ALLOCATE_COMMAND_TYPE: OrderSagaCommandKind.ALLOCATE_INVENTORY,
    routes.RELEASE_COMMAND_TYPE: OrderSagaCommandKind.RELEASE_INVENTORY,
    routes.AUTHORIZE_COMMAND_TYPE: OrderSagaCommandKind.AUTHORIZE_PAYMENT,
    routes.CAPTURE_COMMAND_TYPE: OrderSagaCommandKind.CAPTURE_PAYMENT,
    routes.LOOKUP_CAPTURE_COMMAND_TYPE: OrderSagaCommandKind.RECONCILE_CAPTURE,
    routes.VOID_COMMAND_TYPE: OrderSagaCommandKind.VOID_PAYMENT,
}
_COMMAND_ROUTES = {kind: route for route, kind in _COMMAND_KINDS.items()}
_AUTHORIZATION_ROUTES = {
    routes.AUTHORIZED_EVENT_TYPE,
    routes.DECLINED_EVENT_TYPE,
    routes.AUTHORIZATION_TIMED_OUT_EVENT_TYPE,
}


def is_mass_transit(content_type: str | None) -> bool:
    return (content_type or "").partition(";")[0].strip().lower() == MASS_TRANSIT_JSON


def _encode(
    envelope: MassTransitEnvelope, event_type: str, headers: HeadersType
) -> Message:
    return Message(
        encode_envelope(envelope),
        content_type=MASS_TRANSIT_JSON,
        delivery_mode=DeliveryMode.PERSISTENT,
        type=event_type,
        message_id=str(envelope.message_id),
        correlation_id=str(envelope.message.correlation_id),
        timestamp=envelope.sent_time,
        headers=headers,
    )


def _decode(message: AbstractIncomingMessage) -> MassTransitEnvelope:
    envelope = decode_envelope(message.body, content_type=message.content_type or "")
    if message.message_id and UUID(message.message_id) != envelope.message_id:
        raise ValueError("AMQP MessageId differs from the MassTransit envelope")
    if (
        envelope.correlation_id is not None
        and envelope.correlation_id != envelope.message.correlation_id
    ):
        raise ValueError("MassTransit correlation IDs differ")
    return envelope


def build_saga_command(command: Command, headers: HeadersType) -> Message:
    kind = _COMMAND_KINDS[command.command_type]
    payload = command.payload
    order_id = UUID(command.correlation_id)
    metadata: dict[str, object] = dict(headers)
    body: OrderInventoryCommand | OrderSagaCommand
    if command.command_type in routes.INVENTORY_COMMAND_TYPES:
        lines = (
            tuple(
                OrderSagaLine(
                    UUID(str(line["product_id"])),
                    int(line["quantity"]),
                    int(line.get("unit_price_kopecks", 0)),
                )
                for line in payload["lines"]
            )
            if kind is OrderSagaCommandKind.RESERVE_INVENTORY
            else None
        )
        body = OrderInventoryCommand(
            order_id, kind, lines, int(payload.get("compensation_version", 0))
        )
    else:
        auth = payload.get("authorization_id")
        body = OrderSagaCommand(
            order_id,
            kind,
            None,
            int(payload.get("amount", 0)),
            payload.get("payment_method_token"),
            UUID(str(auth)) if auth is not None else None,
        )
        if kind is OrderSagaCommandKind.RECONCILE_CAPTURE:
            metadata["pf-capture-command-id"] = str(payload["idempotency_key"])
    return _encode(
        MassTransitEnvelope(
            command.command_id,
            body,
            correlation_id=order_id,
            initiator_id=command.causation_id,
            headers=metadata,
        ),
        command.command_type,
        headers,
    )


def decode_saga_command(
    message: AbstractIncomingMessage, *, expected_type: str
) -> Command:
    if not is_mass_transit(message.content_type):
        command = command_from_message(message)
        if command.command_type != expected_type:
            raise ValueError("Command type does not belong to this queue")
        return command

    envelope = _decode(message)
    body = envelope.message
    inventory = expected_type in routes.INVENTORY_COMMAND_TYPES
    expected_contract = OrderInventoryCommand if inventory else OrderSagaCommand
    if not isinstance(body, (OrderInventoryCommand, OrderSagaCommand)) or (
        not isinstance(body, expected_contract)
        or _COMMAND_ROUTES[body.kind] != expected_type
    ):
        raise ValueError("MassTransit command does not belong to this queue")
    payload: dict[str, Any] = {"order_id": str(body.correlation_id)}
    if isinstance(body, OrderInventoryCommand):
        if body.kind is OrderSagaCommandKind.RESERVE_INVENTORY:
            if body.lines is None:
                raise ValueError("Inventory reservation requires lines")
            payload["lines"] = [
                {"product_id": str(line.product_id), "quantity": line.quantity}
                for line in body.lines
            ]
        payload["compensation_version"] = body.compensation_version
    elif body.kind is OrderSagaCommandKind.AUTHORIZE_PAYMENT:
        if body.payment_method_token is None:
            raise ValueError("Payment authorization requires a payment method")
        payload.update(
            amount=body.amount_kopecks, payment_method_token=body.payment_method_token
        )
    elif body.kind is OrderSagaCommandKind.RECONCILE_CAPTURE:
        key = envelope.headers.get("pf-capture-command-id")
        if isinstance(key, str):
            payload["idempotency_key"] = str(UUID(key))
        elif body.authorization_id is None:
            raise ValueError("Payment reconciliation requires a capture reference")
        if body.authorization_id is not None:
            payload["authorization_id"] = str(body.authorization_id)
    elif body.authorization_id is not None:
        payload["authorization_id"] = str(body.authorization_id)
    else:
        raise ValueError("Payment command requires an authorization")
    return Command(
        command_id=envelope.message_id,
        command_type=expected_type,
        causation_id=envelope.initiator_id or envelope.message_id,
        correlation_id=str(body.correlation_id),
        payload=payload,
    )


def _reply_id(source: str, outbox_id: int) -> UUID:
    return uuid5(NAMESPACE_URL, f"productsflow:saga:{source}:{outbox_id}")


def build_saga_reply(row: OutboxRow, *, headers: dict[str, Any]) -> Message:
    event_type = row.event_type
    payload = cast(dict[str, Any], row.payload)
    metadata = dict(headers)
    initiator = None
    body: SagaMessage
    if event_type in routes.INVENTORY_EVENT_TYPES:
        source = "inventory"
        order_id = UUID(str(payload["order_id"]))
        if event_type == routes.RESERVED_EVENT_TYPE:
            body = OrderInventoryReserved(
                order_id,
                tuple(
                    UUID(str(line["product_id"])) for line in payload["confirmed_lines"]
                ),
            )
        elif event_type == routes.ALLOCATED_EVENT_TYPE:
            body = OrderInventoryAllocated(order_id)
        else:
            body = OrderInventoryReleased(
                order_id, int(payload.get("compensation_version", 0))
            )
            metadata["pf-release-reason"] = payload.get("reason", "manual")
    elif event_type in routes.PAYMENT_EVENT_TYPES:
        source = "payment"
        order_id = UUID(str(payload["correlation_id"]))
        auth = UUID(str(payload["authorization_id"]))
        initiator = UUID(str(payload["causation_id"]))
        if event_type in _AUTHORIZATION_ROUTES:
            body = OrderPaymentAuthorized(
                order_id, auth if event_type == routes.AUTHORIZED_EVENT_TYPE else None
            )
            metadata["pf-authorization-result"] = event_type
            metadata["pf-authorization-id"] = str(auth)
        elif event_type == routes.CAPTURED_EVENT_TYPE:
            body = (
                OrderCaptureReconciled(
                    order_id, auth, CaptureReconciliationOutcome.CAPTURED
                )
                if payload.get("reconciled") is True
                else OrderPaymentCaptured(order_id, auth)
            )
        elif event_type == routes.VOIDED_EVENT_TYPE:
            body = OrderPaymentVoided(order_id, auth)
        else:
            body = OrderCaptureReconciled(
                order_id,
                auth,
                CaptureReconciliationOutcome.UNKNOWN
                if event_type == routes.CAPTURE_UNKNOWN_EVENT_TYPE
                else CaptureReconciliationOutcome.NOT_CAPTURED,
            )
    else:
        return build_message(row, headers=headers)
    metadata["pf-outbox-id"] = row.id
    return _encode(
        MassTransitEnvelope(
            _reply_id(source, row.id),
            body,
            correlation_id=order_id,
            initiator_id=initiator,
            sent_time=row.occurred_at,
            headers=metadata,
        ),
        event_type,
        headers,
    )


@dataclass(frozen=True)
class SagaReply:
    event_type: str
    body: bytes
    message_id: int | UUID


def decode_saga_reply(message: AbstractIncomingMessage, *, source: str) -> SagaReply:
    envelope = _decode(message)
    body = envelope.message
    order_id = str(body.correlation_id)
    payload: dict[str, Any]
    if source == "inventory":
        payload = {"order_id": order_id}
        if isinstance(body, OrderInventoryReserved):
            event_type = routes.RESERVED_EVENT_TYPE
            payload["confirmed_lines"] = [
                {"product_id": str(product_id)}
                for product_id in body.confirmed_product_ids
            ]
        elif isinstance(body, OrderInventoryAllocated):
            event_type = routes.ALLOCATED_EVENT_TYPE
        elif isinstance(body, OrderInventoryReleased):
            event_type = routes.RELEASED_EVENT_TYPE
            payload["reason"] = envelope.headers.get("pf-release-reason", "manual")
        else:
            raise ValueError("Expected a MassTransit Inventory result")
    elif source == "payment":
        event_type, payload = _payment_reply(envelope)
    else:
        raise ValueError("Unknown saga reply source")

    outbox_id = envelope.headers.get("pf-outbox-id")
    message_id: int | UUID = envelope.message_id
    if (
        type(outbox_id) is int
        and 0 < outbox_id < 2**63
        and _reply_id(source, outbox_id) == envelope.message_id
    ):
        message_id = outbox_id
    return SagaReply(event_type, json.dumps(payload).encode(), message_id)


def _payment_reply(envelope: MassTransitEnvelope) -> tuple[str, dict[str, Any]]:
    body = envelope.message
    if not isinstance(
        body,
        (
            OrderPaymentAuthorized,
            OrderPaymentCaptured,
            OrderPaymentVoided,
            OrderCaptureReconciled,
        ),
    ):
        raise ValueError("Expected a MassTransit Payment result")
    payload = {
        "correlation_id": str(body.correlation_id),
        "authorization_id": str(body.authorization_id or UUID(int=0)),
        "causation_id": str(envelope.initiator_id or envelope.message_id),
    }
    if isinstance(body, OrderPaymentAuthorized):
        if body.authorization_id is None and isinstance(
            original_id := envelope.headers.get("pf-authorization-id"), str
        ):
            payload["authorization_id"] = str(UUID(original_id))
        if body.authorization_id is not None:
            return routes.AUTHORIZED_EVENT_TYPE, payload
        if (
            envelope.headers.get("pf-authorization-result")
            == routes.AUTHORIZATION_TIMED_OUT_EVENT_TYPE
        ):
            return routes.AUTHORIZATION_TIMED_OUT_EVENT_TYPE, payload
        return routes.DECLINED_EVENT_TYPE, payload
    if isinstance(body, OrderPaymentCaptured):
        return routes.CAPTURED_EVENT_TYPE, payload
    if isinstance(body, OrderPaymentVoided):
        return routes.VOIDED_EVENT_TYPE, payload
    return _CAPTURE_OUTCOMES[body.outcome], payload


_CAPTURE_OUTCOMES = {
    CaptureReconciliationOutcome.CAPTURED: routes.CAPTURED_EVENT_TYPE,
    CaptureReconciliationOutcome.NOT_CAPTURED: routes.CAPTURE_NOT_FOUND_EVENT_TYPE,
    CaptureReconciliationOutcome.UNKNOWN: routes.CAPTURE_UNKNOWN_EVENT_TYPE,
}
