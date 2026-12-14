"""Relay Inventory events with a Kafka checkpoint independent of RabbitMQ."""

import asyncio
import logging

from kernel_platform.outbox.publisher import LeasedOutboxPublisher
from messaging_kafka.outbox import KafkaOutboxTransport, kafka_broker, open_producer
from observability_core.metrics import configure_metrics
from observability_core.outbox_retention import OutboxRetentionCleanup
from observability_core.tracing import configure_tracing
from persistence_postgres.outbox.leased import (
    PostgresLeasedOutbox,
    PostgresOutboxRetentionPruner,
)

from core.container import Container, build_container, resolve, resources
from infrastructure.db.kafka_outbox import kafka_outbox
from infrastructure.metrics.kafka import ObservedKafkaTransport
from settings import Settings, settings

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    options = Settings(**graph.config())
    if not options.inventory_kafka_bootstrap_servers.strip():
        raise ValueError(
            "Inventory Kafka worker requires INVENTORY_KAFKA_BOOTSTRAP_SERVERS"
        )
    if not options.inventory_kafka_events_topic.strip():
        raise ValueError("Inventory Kafka event topic must be nonempty")
    broker = kafka_broker(
        options.inventory_kafka_bootstrap_servers,
        options.inventory_kafka_ca_file,
        production=options.app_env.lower() in {"production", "prod"},
        allow_plaintext=options.inventory_kafka_allow_plaintext,
    )
    configure_tracing("inventory-kafka-outbox-worker")
    configure_metrics("inventory-kafka-outbox-worker")
    async with (
        resources(graph.engine, graph.outbox_listener),
        asyncio.TaskGroup() as tasks,
    ):
        engine = await resolve(graph.engine)
        listener = await resolve(graph.outbox_listener)
        outbox = PostgresLeasedOutbox(engine, table=kafka_outbox)
        if options.inventory_outbox_retention.enabled:
            pruner = PostgresOutboxRetentionPruner(
                engine, table=kafka_outbox, target_name=kafka_outbox.name
            )
            cleanup = OutboxRetentionCleanup(
                [pruner], options.inventory_outbox_retention
            )
            tasks.create_task(cleanup.run())
        while True:
            try:
                async with open_producer(broker) as producer:
                    publisher = LeasedOutboxPublisher(
                        outbox,
                        ObservedKafkaTransport(
                            KafkaOutboxTransport(
                                producer, options.inventory_kafka_events_topic
                            ),
                            options.inventory_kafka_events_topic,
                        ),
                        batch_size=options.inventory_outbox_batch_size,
                    )
                    while True:
                        if not await publisher.run_once():
                            await listener.wait_for_wakeup(
                                options.inventory_outbox_poll_interval_seconds
                            )
            except Exception:
                logger.exception("Inventory Kafka outbox relay interrupted")
                await asyncio.sleep(options.inventory_outbox_reconnect_delay_seconds)


if __name__ == "__main__":
    asyncio.run(main())
