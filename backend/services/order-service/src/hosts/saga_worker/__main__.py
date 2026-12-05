"""Принимает факты Inventory и Payment и применяет переходы саги."""

import asyncio
import logging

import aio_pika
from kernel_platform.consumer import consume
from observability.formatters import configure_logging
from observability.tracing import configure_tracing
from sqlalchemy.ext.asyncio import async_sessionmaker

from hosts.saga_worker.commands.customer_event_handler import (
    build_customer_event_handler,
)
from hosts.saga_worker.commands.inventory_event_handler import (
    build_inventory_event_handler,
)
from hosts.saga_worker.commands.payment_event_handler import build_payment_event_handler
from hosts.saga_worker.saga_watchdog import watch_saga_deadlines
from infrastructure.amqp.reply_topology import (
    declare_customer_deletion_queue,
    declare_order_reply_queues,
)
from infrastructure.db.engine import build_engine
from settings import settings

logger = logging.getLogger(__name__)


async def main() -> None:
    configure_logging(settings.app_env, "order-worker")
    configure_tracing("order-worker")
    engine = build_engine(settings.order_database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with await aio_pika.connect_robust(settings.order_amqp_url) as connection:
            channel = await connection.channel()
            inventory, payment = await declare_order_reply_queues(channel)
            await consume(
                inventory,
                build_inventory_event_handler(
                    session_factory, settings.order_payment_method_token
                ),
                prefetch_count=1,
            )
            await consume(
                payment,
                build_payment_event_handler(session_factory),
                prefetch_count=1,
            )
            customer_events = await declare_customer_deletion_queue(channel)
            await consume(
                customer_events,
                build_customer_event_handler(session_factory),
                prefetch_count=1,
            )
            logger.info("Order saga consumers started")
            await watch_saga_deadlines(session_factory)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
