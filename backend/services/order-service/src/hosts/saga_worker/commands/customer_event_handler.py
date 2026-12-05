"""Преобразует событие Identity в команду анонимизации Order."""

import json
from collections.abc import Awaitable, Callable
from uuid import UUID

from aio_pika.abc import AbstractIncomingMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.commands.apply_customer_deletion import (
    ApplyCustomerDeletionCommand,
    ApplyCustomerDeletionCommandHandler,
)
from infrastructure.amqp.reply_topology import CUSTOMER_DELETED_EVENT_TYPE
from infrastructure.clock import utc_now
from infrastructure.db.unit_of_work import SqlOrderServiceUnitOfWork


def build_customer_event_handler(
    sessions: async_sessionmaker[AsyncSession],
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def handle(message: AbstractIncomingMessage) -> None:
        if (message.type or message.routing_key) != CUSTOMER_DELETED_EVENT_TYPE:
            raise ValueError("Unsupported customer event type")
        if len(message.body) > 64 * 1024:
            raise ValueError("Customer deletion payload is too large")
        try:
            payload = json.loads(message.body)
            customer_id = UUID(payload["user_id"])
        except AttributeError, KeyError, TypeError, ValueError, RecursionError:
            raise ValueError("Invalid customer deletion payload") from None
        if not customer_id.int:
            raise ValueError("Invalid customer deletion payload")
        async with sessions() as session:
            await ApplyCustomerDeletionCommandHandler(
                SqlOrderServiceUnitOfWork(session)
            ).execute(ApplyCustomerDeletionCommand(customer_id, utc_now()))

    return handle
