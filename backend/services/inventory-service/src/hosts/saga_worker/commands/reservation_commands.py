# ruff: noqa: E501
"""Decode reservation commands inside the transaction owned by the consumer."""

import logging
import uuid
from datetime import UTC, datetime
from functools import partial
from typing import Any

from messaging_rabbitmq.commands import Command, CommandHandler
from order_contracts.saga import (
    ALLOCATE_COMMAND_TYPE,
    RELEASE_COMMAND_TYPE,
    RESERVE_COMMAND_TYPE,
)
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.commands.allocate_inventory_reservation import (
    AllocateInventoryReservationCommand,
)
from core.application.commands.release_inventory_reservation import (
    ReleaseInventoryReservationCommand,
)
from core.application.commands.reserve_inventory_lines import (
    ReservationLineRequest,
    ReserveInventoryLinesCommand,
)
from core.container import Container

logger = logging.getLogger(__name__)


def _parse_reserve_payload(payload: dict[str, Any]) -> ReserveInventoryLinesCommand:
    order_id = uuid.UUID(str(payload["order_id"]))
    lines = tuple(
        ReservationLineRequest(
            product_id=uuid.UUID(str(line["product_id"])),
            quantity=int(line["quantity"]),
        )
        for line in payload["lines"]
    )
    return ReserveInventoryLinesCommand(order_id=order_id, lines=lines)


def _parse_release_payload(
    payload: dict[str, Any],
) -> ReleaseInventoryReservationCommand:
    order_id = uuid.UUID(str(payload["order_id"]))
    return ReleaseInventoryReservationCommand(
        order_id=order_id,
        reason="manual",
        compensation_version=int(payload.get("compensation_version", 0)),
    )


def _parse_allocate_payload(
    payload: dict[str, Any],
) -> AllocateInventoryReservationCommand:
    order_id = uuid.UUID(str(payload["order_id"]))
    return AllocateInventoryReservationCommand(order_id=order_id)


async def _handle_reserve_command(
    session: AsyncSession, command: Command, *, graph: Container
) -> None:
    reserve_command = _parse_reserve_payload(command.payload)
    handler = graph.reserve(
        inventory_repo__session=session, reservation_repo__session=session
    )
    await handler.execute(reserve_command, now=datetime.now(UTC))
    logger.info(
        "inventory-worker: processed inventory.reserve.v1 for order_id=%s",
        reserve_command.order_id,
    )


async def _handle_release_command(
    session: AsyncSession, command: Command, *, graph: Container
) -> None:
    release_command = _parse_release_payload(command.payload)
    handler = graph.release(
        inventory_repo__session=session, reservation_repo__session=session
    )
    await handler.execute(release_command)
    logger.info(
        "inventory-worker: processed inventory.release.v1 for order_id=%s",
        release_command.order_id,
    )


async def _handle_allocate_command(
    session: AsyncSession, command: Command, *, graph: Container
) -> None:
    allocate_command = _parse_allocate_payload(command.payload)
    handler = graph.allocate(reservation_repo__session=session)
    await handler.execute(allocate_command)
    logger.info(
        "inventory-worker: processed inventory.allocate.v1 for order_id=%s",
        allocate_command.order_id,
    )


def build_command_handlers(graph: Container) -> dict[str, CommandHandler]:
    return {
        RESERVE_COMMAND_TYPE: partial(_handle_reserve_command, graph=graph),
        RELEASE_COMMAND_TYPE: partial(_handle_release_command, graph=graph),
        ALLOCATE_COMMAND_TYPE: partial(_handle_allocate_command, graph=graph),
    }
