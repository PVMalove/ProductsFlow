"""Применяет сохранённые дедлайны до начала списания."""

import asyncio
import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.commands.time_out_order import TimeOutOrderCommandHandler
from infrastructure.clock import utc_now
from infrastructure.db.cart_repository import CartRepository
from infrastructure.db.order_repository import OrderRepository
from infrastructure.db.saga_command_outbox_repository import SagaCommandOutboxRepository

logger = logging.getLogger(__name__)
_BATCH_SIZE = 20
_POLL_INTERVAL_SECONDS = 5


async def expire_due_orders(
    session_factory: async_sessionmaker[AsyncSession], *, now: datetime
) -> int:
    expired = 0
    for _ in range(_BATCH_SIZE):
        async with session_factory.begin() as session:
            orders = OrderRepository(session)
            order = await orders.claim_due_before_capture(now=now)
            if order is None:
                break
            handler = TimeOutOrderCommandHandler(
                orders, CartRepository(session), SagaCommandOutboxRepository(session)
            )
            await handler.execute(order)
        expired += 1
    return expired


async def watch_saga_deadlines(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    while True:
        try:
            expired = await expire_due_orders(session_factory, now=utc_now())
            if expired:
                logger.info("Expired %s order saga steps before capture", expired)
        except Exception:
            logger.exception("Order saga watchdog failed")
        await asyncio.sleep(_POLL_INTERVAL_SECONDS)
