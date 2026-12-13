"""Публикует команды саги и доменные события из транзакционного outbox."""

import asyncio
import logging

from aio_pika import ExchangeType
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from messaging_rabbitmq.outbox import OutboxPublisher
from messaging_rabbitmq.topology import COMMANDS_EXCHANGE_NAME, declare_command_topology
from observability.formatters import configure_logging
from observability_core.tracing import configure_tracing
from order_contracts.saga import COMMAND_TYPES
from persistence_postgres.outbox.listener import OutboxListener

from core.container import Container, build_container, resolve, resources
from infrastructure.amqp.reply_topology import (
    declare_customer_deletion_queue,
    declare_order_reply_queues,
)
from infrastructure.amqp.reservation_outbox_publisher import ReservationOutboxPublisher
from settings import Settings, settings

logger = logging.getLogger(__name__)


async def _drain_loop(
    publisher: ReservationOutboxPublisher | OutboxPublisher,
    listener: OutboxListener,
    name: str,
    interval_seconds: float,
) -> None:
    while True:
        try:
            await publisher.run_once()
        except Exception:
            logger.exception("Order outbox drain failed for %s", name)
            await asyncio.sleep(interval_seconds)
        else:
            await listener.wait_for_wakeup(interval_seconds)


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    options = Settings(**graph.config())
    configure_logging(options.app_env, "order-outbox-worker")
    configure_tracing("order-outbox-worker")
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)
        command_channel = await connection.channel(on_return_raises=True)
        event_channel = await connection.channel(on_return_raises=True)

        # Ответ может прийти раньше запуска consumer-процесса.
        await declare_order_reply_queues(command_channel)
        await declare_customer_deletion_queue(command_channel)
        for command_type in COMMAND_TYPES:
            await declare_command_topology(command_channel, command_type)
        commands = await command_channel.declare_exchange(
            COMMANDS_EXCHANGE_NAME, ExchangeType.TOPIC, durable=True
        )
        events = await event_channel.declare_exchange(
            EVENTS_EXCHANGE_NAME, ExchangeType.TOPIC, durable=True
        )

        command_publisher = ReservationOutboxPublisher(
            session_factory, commands, use_mass_transit=options.saga_masstransit_publish
        )
        logger.info("Order outbox publishers started")
        async with (
            resources(graph.command_listener, graph.outbox_listener),
            asyncio.TaskGroup() as tasks,
        ):
            command_listener = await resolve(graph.command_listener)
            event_listener = await resolve(graph.outbox_listener)
            tasks.create_task(
                _drain_loop(
                    command_publisher,
                    command_listener,
                    "reservation_outbox",
                    options.order_outbox_poll_interval_seconds,
                )
            )
            tasks.create_task(
                _drain_loop(
                    OutboxPublisher(session_factory, events),
                    event_listener,
                    "outbox_messages",
                    options.order_outbox_poll_interval_seconds,
                )
            )


if __name__ == "__main__":
    asyncio.run(main())
