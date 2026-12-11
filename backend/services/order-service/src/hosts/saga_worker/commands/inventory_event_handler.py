# ruff: noqa: E501
"""Message-driven адаптер событий inventory (issue #372, D7/D8; issue #375,
D7) — мирует `api/worker.py`-style consumer'ов #367/#369's
`handle_product_event`: собственный `processed_messages`-гейт по
`(source, message_id)` (issue #375, D4) + делегирование бизнес-применения
`ApplyReservationResultCommandHandler` (`inventory.reserved.v1`),
`ApplyReservationReleaseCommandHandler` (`inventory.released.v1`) или
`ApplyAllocationResultCommandHandler` (`inventory.allocated.v1`, issue #376,
D7) — чистые функции, без AMQP-деталей. Тип события выбирает route в одной
таблице `_ROUTES` (issue #376, R6). Одна очередь на producer сохраняет
порядок событий inventory при `prefetch_count=1`."""

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from aio_pika.abc import AbstractIncomingMessage
from messaging_rabbitmq.saga import decode_saga_reply, is_mass_transit
from order_contracts.saga import (
    ALLOCATED_EVENT_TYPE,
    INVENTORY_EVENT_TYPES,
    RELEASED_EVENT_TYPE,
    RESERVED_EVENT_TYPE,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.commands.apply_allocation_result import (
    ApplyAllocationResultCommand,
    ApplyAllocationResultCommandHandler,
)
from core.application.commands.apply_reservation_release import (
    ApplyReservationReleaseCommand,
    ApplyReservationReleaseCommandHandler,
)
from core.application.commands.apply_reservation_result import (
    ApplyReservationResultCommand,
    ApplyReservationResultCommandHandler,
)
from core.domain.entities.order import ReleaseReason
from hosts.saga_worker.commands.inbox import (
    INVENTORY_SOURCE,
    ParsedEvent,
    claim_message,
    parse_outbox_message_id,
)
from infrastructure.db.cart_repository import CartRepository
from infrastructure.db.order_repository import OrderRepository
from infrastructure.db.saga_command_outbox_repository import (
    SagaCommandOutboxRepository,
)

logger = logging.getLogger(__name__)


def _event_type(message: AbstractIncomingMessage) -> str:
    event_type = message.type or message.routing_key
    if event_type not in INVENTORY_EVENT_TYPES:
        raise ValueError(f"Unsupported reservation event type: {event_type!r}")
    return event_type


def _json_object(body: bytes) -> dict[str, Any]:
    try:
        payload: object = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Reservation event payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Reservation event payload must be a JSON object")
    return payload


def parse_reservation_result(body: bytes) -> ApplyReservationResultCommand:
    """Парсит `InventoryReserved.to_payload()` (inventory-service, issue
    #370, находка 7) — только `order_id`/`confirmed_lines[].product_id`
    нужны для применения результата."""
    payload = _json_object(body)

    try:
        order_id = uuid.UUID(str(payload["order_id"]))
        confirmed_product_ids = frozenset(
            uuid.UUID(str(line["product_id"])) for line in payload["confirmed_lines"]
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid reservation event payload: {payload!r}") from exc

    return ApplyReservationResultCommand(
        order_id=order_id, confirmed_product_ids=confirmed_product_ids
    )


def parse_reservation_release(body: bytes) -> ApplyReservationReleaseCommand:
    """Парсит payload `inventory.released.v1` (`{order_id, reason,
    released_lines}`). Любой `reason` означает, что резерв освобождён;
    только `expired` (issue #377, D7) дополнительно переводит незавершённый
    Order в `EXPIRED`, всё остальное — освобождение по команде Saga
    (`ReleaseReason.MANUAL`), как до #377."""
    payload = _json_object(body)

    try:
        order_id = uuid.UUID(str(payload["order_id"]))
    except (KeyError, ValueError) as exc:
        raise ValueError(f"Invalid reservation event payload: {payload!r}") from exc
    reason = (
        ReleaseReason.EXPIRED
        if payload.get("reason") == ReleaseReason.EXPIRED
        else ReleaseReason.MANUAL
    )

    return ApplyReservationReleaseCommand(order_id=order_id, reason=reason)


def parse_allocation_result(body: bytes) -> ApplyAllocationResultCommand:
    """Парсит payload `inventory.allocated.v1` (`{order_id,
    allocated_lines}`, issue #376, D7) — для перехода к capture нужен только
    `order_id`."""
    payload = _json_object(body)

    try:
        order_id = uuid.UUID(str(payload["order_id"]))
    except (KeyError, ValueError) as exc:
        raise ValueError(f"Invalid reservation event payload: {payload!r}") from exc

    return ApplyAllocationResultCommand(order_id=order_id)


def _route_reserved(body: bytes, payment_method_token: str) -> ParsedEvent:
    command = parse_reservation_result(body)

    async def apply(session: AsyncSession) -> None:
        await ApplyReservationResultCommandHandler(
            OrderRepository(session),
            CartRepository(session),
            SagaCommandOutboxRepository(session),
            payment_method_token=payment_method_token,
        ).execute(command)

    return ParsedEvent(command.order_id, apply)


def _route_released(body: bytes, _payment_method_token: str) -> ParsedEvent:
    command = parse_reservation_release(body)

    async def apply(session: AsyncSession) -> None:
        await ApplyReservationReleaseCommandHandler(
            OrderRepository(session),
            CartRepository(session),
            SagaCommandOutboxRepository(session),
        ).execute(command)

    return ParsedEvent(command.order_id, apply)


def _route_allocated(body: bytes, _payment_method_token: str) -> ParsedEvent:
    command = parse_allocation_result(body)

    async def apply(session: AsyncSession) -> None:
        await ApplyAllocationResultCommandHandler(
            OrderRepository(session), SagaCommandOutboxRepository(session)
        ).execute(command)

    return ParsedEvent(command.order_id, apply)


_ROUTES: dict[str, Callable[[bytes, str], ParsedEvent]] = {
    RESERVED_EVENT_TYPE: _route_reserved,
    RELEASED_EVENT_TYPE: _route_released,
    ALLOCATED_EVENT_TYPE: _route_allocated,
}


async def handle_inventory_event(
    message: AbstractIncomingMessage,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    payment_method_token: str,
) -> None:
    if is_mass_transit(message.content_type):
        reply = decode_saga_reply(message, source=INVENTORY_SOURCE)
        event_type, body, message_id = reply.event_type, reply.body, reply.message_id
    else:
        event_type, body = _event_type(message), message.body
        message_id = parse_outbox_message_id(message)
    event = _ROUTES[event_type](body, payment_method_token)

    async with session_factory() as session:
        async with session.begin():
            if not await claim_message(
                session, source=INVENTORY_SOURCE, message_id=message_id
            ):
                logger.info(
                    "order-worker: %s message %s already processed; skipping",
                    INVENTORY_SOURCE,
                    message_id,
                )
                return

            await event.apply(session)

    logger.info(
        "order-worker: applied %s for order_id=%s at outbox message %s",
        event_type,
        event.order_id,
        message_id,
    )


def build_inventory_event_handler(
    session_factory: async_sessionmaker[AsyncSession],
    payment_method_token: str,
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def _handler(message: AbstractIncomingMessage) -> None:
        await handle_inventory_event(
            message, session_factory, payment_method_token=payment_method_token
        )

    return _handler
