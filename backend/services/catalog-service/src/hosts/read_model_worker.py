"""Projects order sales and inventory stock into Catalog PostgreSQL."""

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Annotated

import aio_pika
from aio_pika.abc import AbstractIncomingMessage
from kernel_platform.consumer import consume
from kernel_platform.topology import declare_topology
from observability.tracing import configure_tracing
from pydantic import AwareDatetime, BaseModel, Field, Strict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.engine import build_engine
from infrastructure.db.product_sales import project_order_sales
from infrastructure.db.product_stock import project_stock_snapshot
from infrastructure.settings import settings

logger = logging.getLogger(__name__)
ORDER_COMPLETED = "order.completed.v1"
SALES_QUEUE = "catalog.sales-events"
STOCK_UPDATED = "inventory.stock_updated.v1"
STOCK_QUEUE = "catalog.stock-events"


class SoldItem(BaseModel):
    product_id: uuid.UUID
    quantity: Annotated[int, Strict(), Field(gt=0, le=2_147_483_647)]


class CompletedOrder(BaseModel):
    order_id: uuid.UUID
    completed_at: AwareDatetime | None = None
    items: Annotated[list[SoldItem], Field(min_length=1)] | None = None


def build_sales_event_handler(
    sessions: async_sessionmaker[AsyncSession],
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def handle(message: AbstractIncomingMessage) -> None:
        if (message.type or message.routing_key) != ORDER_COMPLETED:
            raise ValueError("Unsupported Catalog sales event")
        order = CompletedOrder.model_validate_json(message.body)
        if order.items is None and order.completed_at is None:
            # Legacy v1 events did not contain any facts about individual products.
            logger.warning(
                "Order completion has no sales data",
                extra={"order_id": str(order.order_id)},
            )
            return
        if order.items is None or order.completed_at is None:
            raise ValueError("Order completion requires sold items and completion time")
        quantities: Counter[uuid.UUID] = Counter()
        for item in order.items:
            quantities[item.product_id] += item.quantity
        async with sessions.begin() as session:
            await project_order_sales(
                session,
                order_id=order.order_id,
                completed_at=order.completed_at,
                quantities=quantities,
            )

    return handle


class StockSnapshot(BaseModel):
    product_id: uuid.UUID
    available_stock: Annotated[int, Strict(), Field(ge=0, le=2_147_483_647)]
    reserved_stock: Annotated[int, Strict(), Field(ge=0, le=2_147_483_647)]


def build_stock_event_handler(
    sessions: async_sessionmaker[AsyncSession],
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def handle(message: AbstractIncomingMessage) -> None:
        if (message.type or message.routing_key) != STOCK_UPDATED:
            raise ValueError("Unsupported Catalog stock event")
        if message.message_id is None:
            raise ValueError("Inventory snapshot requires its outbox ID")
        outbox_id = int(message.message_id)
        if not 0 < outbox_id <= 9_223_372_036_854_775_807:
            raise ValueError("Inventory snapshot outbox ID is out of range")
        stock = StockSnapshot.model_validate_json(message.body)
        async with sessions.begin() as session:
            await project_stock_snapshot(
                session,
                product_id=stock.product_id,
                available_stock=stock.available_stock,
                reserved_stock=stock.reserved_stock,
                outbox_id=outbox_id,
            )

    return handle


async def main() -> None:
    configure_tracing("catalog-read-model-worker")
    engine = build_engine(settings.catalog_database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with await aio_pika.connect_robust(
            settings.catalog_amqp_url
        ) as connection:
            channel = await connection.channel()
            queue = await declare_topology(
                channel,
                service_name="catalog",
                queue_name=SALES_QUEUE,
                routing_keys=(ORDER_COMPLETED,),
            )
            await consume(queue, build_sales_event_handler(sessions), prefetch_count=1)
            stock_channel = await connection.channel()
            stock_queue = await declare_topology(
                stock_channel,
                service_name="catalog",
                queue_name=STOCK_QUEUE,
                routing_keys=(STOCK_UPDATED,),
            )
            await consume(
                stock_queue, build_stock_event_handler(sessions), prefetch_count=1
            )
            logger.info("Catalog sales and stock consumers started")
            await asyncio.Future()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
