"""Relay the Order Kafka outbox with its own PostgreSQL pool and producer."""

import asyncio
import logging

from messaging_kafka.outbox import OrderKafkaDelivery, kafka_broker, open_producer
from observability.formatters import configure_logging
from observability_core.metrics import configure_metrics
from observability_core.tracing import configure_tracing
from sqlalchemy.ext.asyncio import async_sessionmaker

from infrastructure.db.engine import build_engine
from infrastructure.db.kafka_outbox import publish_kafka_once
from infrastructure.kafka.telemetry import observe_publish
from settings import Settings, settings

logger = logging.getLogger(__name__)


async def main(options: Settings = settings) -> None:
    configure_logging(options.app_env, "order-kafka-outbox-worker")
    if not options.order_kafka_bootstrap_servers:
        logger.info("Order Kafka relay is disabled")
        await asyncio.Event().wait()
        return

    broker = kafka_broker(
        options.order_kafka_bootstrap_servers,
        options.order_kafka_ca_file,
        production=options.app_env.lower() in {"prod", "production"},
        allow_plaintext=options.order_kafka_allow_plaintext,
    )
    configure_tracing("order-kafka-outbox-worker")
    configure_metrics("order-kafka-outbox-worker")
    engine = build_engine(
        options.order_database_url,
        pool_size=options.db_pool_size,
        max_overflow=options.db_max_overflow,
        pool_recycle=options.db_pool_recycle,
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    interval = options.order_outbox_poll_interval_seconds
    try:
        while True:
            try:
                async with open_producer(broker) as producer:
                    topic = options.order_kafka_events_topic
                    delivery = observe_publish(
                        OrderKafkaDelivery(producer, topic), topic
                    )
                    while True:
                        if not await publish_kafka_once(sessions, delivery):
                            await asyncio.sleep(interval)
            except Exception:
                logger.exception("Order Kafka event relay retry")
                await asyncio.sleep(interval)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
