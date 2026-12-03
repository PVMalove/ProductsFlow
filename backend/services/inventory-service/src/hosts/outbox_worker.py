import asyncio
import logging

import aio_pika
from kernel_platform.outbox.listener import OutboxListener, to_asyncpg_dsn
from kernel_platform.outbox.publisher import OutboxPublisher
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from kernel_platform.topology import declare_topology
from observability.tracing import configure_tracing
from sqlalchemy.ext.asyncio import async_sessionmaker

from contracts.stock_events import STOCK_PROJECTION_QUEUE, STOCK_UPDATED
from infrastructure.db.engine import build_engine
from settings import settings

logger = logging.getLogger(__name__)


async def main() -> None:
    """Publishes Inventory's transactional-outbox rows to RabbitMQ.

    `InventoryAdjusted`, ADR 0016/0010, issue #367."""
    configure_tracing("inventory-outbox-worker")
    engine = build_engine(settings.inventory_database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with await aio_pika.connect_robust(
            settings.inventory_amqp_url
        ) as connection:
            channel = await connection.channel()
            exchange = await channel.declare_exchange(
                EVENTS_EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True
            )
            await declare_topology(
                channel,
                service_name="catalog",
                queue_name=STOCK_PROJECTION_QUEUE,
                routing_keys=(STOCK_UPDATED,),
            )
            publisher = OutboxPublisher(session_factory, exchange)
            listener_dsn = to_asyncpg_dsn(settings.inventory_database_url)
            async with OutboxListener(listener_dsn) as listener:
                logger.info("inventory-outbox-worker: publisher started")
                while True:
                    try:
                        await publisher.run_once()
                        await listener.wait_for_wakeup(
                            settings.inventory_outbox_poll_interval_seconds
                        )
                    except Exception:
                        logger.exception(
                            "inventory-outbox-worker: publisher loop failed"
                        )
                        await asyncio.sleep(
                            settings.inventory_outbox_poll_interval_seconds
                        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
