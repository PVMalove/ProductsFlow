import asyncio
import logging
from uuid import UUID

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.errors import KafkaError
from aiokafka.structs import ConsumerRecord
from messaging_kafka.codec import (
    CONTENT_TYPE,
    SCHEMA_VERSION,
    dead_letter_topic,
    try_decode,
)
from messaging_kafka.outbox import ORDER_COMPLETED, BrokerOptions, open_producer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.sales_projection import project_sales_body

logger = logging.getLogger(__name__)


def _order_id(message: ConsumerRecord) -> UUID:
    fields = dict(message.headers)
    decoded, reason = try_decode(
        message.key,
        message.value,
        message.headers,
        message.timestamp,
        aggregate_id_header="order-id",
    )
    if decoded is None:
        raise ValueError(reason)
    if (
        decoded.event_type != ORDER_COMPLETED
        or fields.get(SCHEMA_VERSION) != b"1"
        or fields.get(CONTENT_TYPE) != b"application/json"
        or message.key != fields.get("order-id")
        or message.key is None
    ):
        raise ValueError("Invalid sales Kafka envelope")
    return UUID(decoded.partition_key)


async def _consume(
    consumer: AIOKafkaConsumer,
    dead_letters: AIOKafkaProducer,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async for message in consumer:
        try:
            await project_sales_body(
                sessions, message.value, wire_order_id=_order_id(message)
            )
        except KeyError, ValueError, AttributeError:
            async with asyncio.timeout(10):
                await dead_letters.send_and_wait(
                    dead_letter_topic(message.topic),
                    message.value or b"",
                    key=message.key,
                    headers=[
                        *message.headers,
                        ("dlq-reason", b"invalid_sales_event"),
                        ("dlq-source-topic", message.topic.encode()),
                        ("dlq-source-partition", str(message.partition).encode()),
                        ("dlq-source-offset", str(message.offset).encode()),
                    ],
                )
            logger.warning("Invalid Catalog sales event moved to Kafka DLQ")
        await consumer.commit(
            {TopicPartition(message.topic, message.partition): message.offset + 1}
        )


async def kafka_sales_forever(
    sessions: async_sessionmaker[AsyncSession],
    broker: BrokerOptions,
    topic: str,
    group_id: str,
) -> None:
    while True:
        consumer = AIOKafkaConsumer(
            topic,
            **broker,
            group_id=group_id,
            auto_offset_reset="earliest",
            enable_auto_commit=False,
            isolation_level="read_committed",
        )
        try:
            async with open_producer(broker) as dead_letters:
                await consumer.start()
                await _consume(consumer, dead_letters, sessions)
        except (KafkaError, ConnectionError, SQLAlchemyError, TimeoutError) as error:
            logger.warning(
                "Catalog Kafka sales consumer retrying (%s)", type(error).__name__
            )
        finally:
            await consumer.stop()
        await asyncio.sleep(5)
