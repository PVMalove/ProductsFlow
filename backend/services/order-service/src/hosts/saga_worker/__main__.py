"""Принимает факты Inventory и Payment и применяет переходы саги."""

import asyncio
import logging

from messaging_rabbitmq.consumer import consume
from observability.formatters import configure_logging
from observability_core.metrics import configure_metrics
from observability_core.tracing import configure_tracing

from core.container import Container, build_container, resolve, resources
from hosts.saga_worker.commands.customer_event_handler import (
    build_customer_event_handler,
)
from hosts.saga_worker.commands.inventory_event_handler import (
    build_inventory_event_handler,
)
from hosts.saga_worker.commands.payment_event_handler import build_payment_event_handler
from hosts.saga_worker.kafka_replies import consume_kafka_replies
from hosts.saga_worker.saga_watchdog import watch_saga_deadlines
from infrastructure.amqp.reply_topology import (
    declare_customer_deletion_queue,
    declare_order_reply_queues,
)
from settings import Settings, settings

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    configure_logging(graph.config.app_env(), "order-worker")
    configure_tracing("order-worker")
    configure_metrics("order-worker")
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel()
        inventory, payment = await declare_order_reply_queues(channel)
        await consume(
            inventory,
            build_inventory_event_handler(
                session_factory, graph.config.order_payment_method_token()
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
        options = Settings(**graph.config())
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(watch_saga_deadlines(session_factory))
            if options.order_kafka_saga_replies_enabled:
                tasks.create_task(consume_kafka_replies(session_factory, options))


if __name__ == "__main__":
    asyncio.run(main())
