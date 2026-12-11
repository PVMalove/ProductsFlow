import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import aio_pika
import pytest
from aio_pika.abc import AbstractChannel
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.topology import declare_topology
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from hosts.read_model_worker import (
    ORDER_COMPLETED,
    SALES_QUEUE,
    STOCK_QUEUE,
    STOCK_UPDATED,
    build_sales_event_handler,
    build_stock_event_handler,
)
from infrastructure.db.product_sales import ProductSalesRow
from infrastructure.db.product_stock import ProductStockRow

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_sales_projection_applies_duplicate_and_late_orders_once(
    channel: AbstractChannel, db_engine: AsyncEngine
) -> None:
    sessions = async_sessionmaker(db_engine)
    queue = await declare_topology(
        channel,
        service_name="catalog",
        queue_name=SALES_QUEUE,
        routing_keys=(ORDER_COMPLETED,),
    )
    exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    consumer = await consume(
        queue, build_sales_event_handler(sessions), prefetch_count=1
    )
    latest = datetime(2026, 4, 10, tzinfo=UTC)
    product = uuid.uuid4()
    other = uuid.uuid4()
    order = uuid.uuid4()

    async def publish(
        order_id: uuid.UUID, at: datetime, items: list[tuple[uuid.UUID, int]]
    ) -> None:
        payload = {
            "order_id": str(order_id),
            "completed_at": at.isoformat(),
            "items": [
                {"product_id": str(product_id), "quantity": quantity}
                for product_id, quantity in items
            ],
        }
        await exchange.publish(
            aio_pika.Message(json.dumps(payload).encode(), type=ORDER_COMPLETED),
            routing_key=ORDER_COMPLETED,
        )

    try:
        await publish(order, latest, [(product, 4), (product, 1), (other, 3)])
        await publish(order, latest, [(product, 4), (product, 1), (other, 3)])
        await publish(uuid.uuid4(), latest - timedelta(days=1), [(product, 2)])
        async with asyncio.timeout(10):
            while True:
                async with sessions() as session:
                    row = await session.get(ProductSalesRow, product)
                    other_row = await session.get(ProductSalesRow, other)
                    if row is not None and row.total_sold >= 7:
                        assert row.total_sold == 7
                        assert row.last_sold_at == latest
                        assert other_row is not None
                        assert other_row.total_sold == 3
                        break
                await asyncio.sleep(0.05)
    finally:
        await queue.cancel(consumer)


async def test_stock_projection_keeps_latest_committed_snapshot(
    channel: AbstractChannel, db_engine: AsyncEngine
) -> None:
    sessions = async_sessionmaker(db_engine)
    queue = await declare_topology(
        channel,
        service_name="catalog",
        queue_name=STOCK_QUEUE,
        routing_keys=(STOCK_UPDATED,),
    )
    exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    consumer = await consume(
        queue, build_stock_event_handler(sessions), prefetch_count=1
    )
    product = uuid.uuid4()
    last_delivery = uuid.uuid4()

    try:
        for product_id, version, available, reserved in (
            (product, 32, 4, 2),
            (product, 31, 6, 0),
            (product, 32, 4, 2),
            (last_delivery, 33, 0, 0),
        ):
            payload = {
                "product_id": str(product_id),
                "available_stock": available,
                "reserved_stock": reserved,
            }
            await exchange.publish(
                aio_pika.Message(
                    json.dumps(payload).encode(),
                    type=STOCK_UPDATED,
                    message_id=str(version),
                ),
                routing_key=STOCK_UPDATED,
            )

        async with asyncio.timeout(10):
            while True:
                async with sessions() as session:
                    if await session.get(ProductStockRow, last_delivery) is not None:
                        projected = await session.get(ProductStockRow, product)
                        assert projected is not None
                        assert projected.last_outbox_id == 32
                        assert (
                            projected.available_stock,
                            projected.reserved_stock,
                        ) == (4, 2)
                        break
                await asyncio.sleep(0.05)
    finally:
        await queue.cancel(consumer)
