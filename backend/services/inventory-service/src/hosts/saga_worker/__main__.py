"""Собирает обработчики склада и запускает очистку просроченных резервов."""

import asyncio
import logging
from functools import partial

from messaging_rabbitmq.commands import consume_command
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.saga import decode_saga_command
from messaging_rabbitmq.topology import declare_command_topology, declare_topology
from observability_core.metrics import configure_metrics
from observability_core.tracing import configure_tracing
from prometheus_client import start_http_server

from core.container import Container, build_container, resolve, resources
from hosts.saga_worker.commands.reservation_commands import build_command_handlers
from hosts.saga_worker.cron import reservation_sweep
from hosts.saga_worker.product_events import (
    PRODUCT_EVENT_TYPES,
    QUEUE_NAME,
    build_product_event_handler,
)
from infrastructure.metrics.saga import InventorySagaMetrics
from settings import settings

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    configure_tracing("inventory-worker")
    configure_metrics("inventory-worker")
    metrics = InventorySagaMetrics()
    port = graph.config.inventory_saga_metrics_port()
    if not port:
        await _consume(graph, metrics)
        return
    server, thread = start_http_server(port, registry=metrics.registry)
    try:
        await _consume(graph, metrics)
    finally:
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        thread.join()


async def _consume(graph: Container, metrics: InventorySagaMetrics) -> None:
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel()
        queue = await declare_topology(
            channel,
            service_name="inventory",
            queue_name=QUEUE_NAME,
            routing_keys=PRODUCT_EVENT_TYPES,
        )
        await consume(
            queue, build_product_event_handler(session_factory, graph), prefetch_count=1
        )
        logger.info("inventory-worker: product-event consumer started")

        for command_type, handler in build_command_handlers(graph, metrics).items():
            command_queue = await declare_command_topology(channel, command_type)
            await consume_command(
                command_queue,
                session_factory,
                handler,
                decode=partial(decode_saga_command, expected_type=command_type),
            )
        logger.info("inventory-worker: reservation command consumers started")

        if not graph.config.inventory_reservation_sweep_enabled():
            logger.info("inventory-worker: reservation TTL sweep is disabled")
            await asyncio.Future()
            return

        await reservation_sweep.run(
            session_factory,
            graph,
            interval_seconds=graph.config.inventory_reservation_sweep_interval_seconds(),
            metrics=metrics,
        )


if __name__ == "__main__":
    asyncio.run(main())
