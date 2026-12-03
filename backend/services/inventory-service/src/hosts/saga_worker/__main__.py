"""Собирает обработчики склада и запускает очистку просроченных резервов."""

import asyncio
import logging

import aio_pika
from kernel_platform.commands import consume_command
from kernel_platform.consumer import consume
from kernel_platform.topology import declare_command_topology, declare_topology
from observability.tracing import configure_tracing
from sqlalchemy.ext.asyncio import async_sessionmaker

from hosts.saga_worker.commands.reservation_commands import COMMAND_HANDLERS
from hosts.saga_worker.cron import reservation_sweep
from hosts.saga_worker.product_events import (
    PRODUCT_EVENT_TYPES,
    QUEUE_NAME,
    build_product_event_handler,
)
from infrastructure.db.engine import build_engine
from settings import settings

logger = logging.getLogger(__name__)


async def main() -> None:
    configure_tracing("inventory-worker")
    engine = build_engine(settings.inventory_database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with await aio_pika.connect_robust(
            settings.inventory_amqp_url
        ) as connection:
            channel = await connection.channel()
            queue = await declare_topology(
                channel,
                service_name="inventory",
                queue_name=QUEUE_NAME,
                routing_keys=PRODUCT_EVENT_TYPES,
            )
            await consume(
                queue, build_product_event_handler(session_factory), prefetch_count=1
            )
            logger.info("inventory-worker: product-event consumer started")

            for command_type, handler in COMMAND_HANDLERS.items():
                command_queue = await declare_command_topology(channel, command_type)
                await consume_command(command_queue, session_factory, handler)
            logger.info("inventory-worker: reservation command consumers started")

            await reservation_sweep.run(
                session_factory,
                interval_seconds=settings.inventory_reservation_sweep_interval_seconds,
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
