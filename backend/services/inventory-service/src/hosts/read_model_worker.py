"""Build Inventory MongoDB views from Kafka with manual offset commits."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.errors import KafkaError
from aiokafka.structs import ConsumerRecord
from messaging_kafka.codec import dead_letter_topic, encode_dead_letter, try_decode
from messaging_kafka.outbox import kafka_broker, open_producer
from observability_core.tracing import configure_tracing
from pymongo.errors import PyMongoError

from core.application.inventory_projection import (
    InvalidProjection,
    InventoryProjectionStore,
    project_inventory,
)
from infrastructure.mongo.read_model import open_read_model
from settings import Settings, settings

logger = logging.getLogger(__name__)


async def _process(
    message: ConsumerRecord,
    producer: AIOKafkaProducer,
    store: InventoryProjectionStore,
) -> None:
    envelope, invalid = try_decode(
        message.key, message.value, message.headers, message.timestamp
    )
    if envelope is not None:
        try:
            payload = json.loads(envelope.payload_json)
            if not isinstance(payload, dict):
                raise InvalidProjection("invalid_payload")
            projection = project_inventory(
                envelope.event_type, payload, envelope.occurred_at
            )
        except json.JSONDecodeError:
            invalid = "invalid_payload:json"
        except InvalidProjection as exc:
            invalid = f"invalid_payload:{exc}"
        else:
            if projection is not None:
                await store.upsert(projection)
            return

    dlq = encode_dead_letter(
        message.topic, message.key, message.value or b"", invalid or "invalid_envelope"
    )
    async with asyncio.timeout(10):
        await producer.send_and_wait(
            dead_letter_topic(message.topic),
            dlq.value,
            key=dlq.key,
            headers=list(dlq.headers),
        )


async def main(options: Settings = settings) -> None:
    if not options.inventory_mongo_url:
        raise ValueError("Inventory projector requires INVENTORY_MONGO_URL")
    if not options.inventory_kafka_bootstrap_servers.strip():
        raise ValueError(
            "Inventory projector requires INVENTORY_KAFKA_BOOTSTRAP_SERVERS"
        )
    broker = kafka_broker(
        options.inventory_kafka_bootstrap_servers,
        options.inventory_kafka_ca_file,
        production=options.app_env.lower() in {"prod", "production"},
        allow_plaintext=options.inventory_kafka_allow_plaintext,
    )
    configure_tracing("inventory-read-model-worker")
    async with asynccontextmanager(open_read_model)(
        options.inventory_mongo_url,
        options.inventory_mongo_database,
        options.inventory_mongo_write_concern,
        options.inventory_mongo_read_preference,
        options.inventory_mongo_max_staleness_seconds,
    ) as store:
        if store is None:
            raise ValueError("Inventory projector requires INVENTORY_MONGO_URL")
        while True:
            consumer = AIOKafkaConsumer(
                options.inventory_kafka_events_topic,
                **broker,
                group_id=options.inventory_kafka_read_group,
                enable_auto_commit=False,
                isolation_level="read_committed",
                auto_offset_reset="earliest",
            )
            try:
                await store.ensure_indexes()
                async with consumer, open_producer(broker) as producer:
                    async for message in consumer:
                        await _process(message, producer, store)
                        await consumer.commit(
                            {
                                TopicPartition(
                                    message.topic, message.partition
                                ): message.offset + 1
                            }
                        )
            except KafkaError, PyMongoError, ConnectionError, TimeoutError:
                logger.exception(
                    "Inventory read-model consumer restarting from committed offsets"
                )
                await asyncio.sleep(options.inventory_outbox_reconnect_delay_seconds)


if __name__ == "__main__":
    asyncio.run(main())
