"""Build Inventory MongoDB views from Kafka with manual offset commits."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError
from messaging_kafka.codec import dead_letter_topic, encode_dead_letter, try_decode
from messaging_kafka.consumer import KafkaRecord, consume_cooperatively
from messaging_kafka.outbox import kafka_broker, open_producer
from observability_core.metrics import configure_metrics
from observability_core.tracing import configure_tracing
from pymongo.errors import PyMongoError

from core.application.inventory_projection import (
    InvalidProjection,
    InventoryProjectionStore,
    project_inventory,
)
from infrastructure.metrics.cqrs import observe
from infrastructure.metrics.kafka import record_consumed, record_dead_letter
from infrastructure.mongo.read_model import open_read_model
from settings import Settings, settings

logger = logging.getLogger(__name__)


async def _process(
    message: KafkaRecord,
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
            if projection is None:
                record_consumed(message.topic, envelope.event_type, "skipped")
                return
            try:
                name = (
                    "ProjectInventoryStockCommand"
                    if projection.kind == "stock"
                    else "ProjectInventoryReservationCommand"
                )
                await observe(name, "command", store.upsert(projection))
            except Exception:
                record_consumed(message.topic, envelope.event_type, "failure")
                raise
            record_consumed(message.topic, envelope.event_type, "success")
            return

    reason = invalid or "invalid_envelope"
    dlq = encode_dead_letter(message.topic, message.key, message.value or b"", reason)
    async with asyncio.timeout(10):
        await producer.send_and_wait(
            dead_letter_topic(message.topic),
            dlq.value,
            key=dlq.key,
            headers=list(dlq.headers),
        )
    record_dead_letter(message.topic, reason.split(":", 1)[0])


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
    configure_metrics("inventory-read-model-worker")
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
            try:
                await store.ensure_indexes()
                async with open_producer(broker) as producer:

                    async def process(record: KafkaRecord) -> None:
                        await _process(record, producer, store)

                    await consume_cooperatively(
                        broker,
                        topic=options.inventory_kafka_events_topic,
                        group_id=options.inventory_kafka_read_group,
                        ca_file=options.inventory_kafka_ca_file,
                        process=process,
                    )
            except KafkaError, PyMongoError, ConnectionError, TimeoutError:
                logger.exception(
                    "Inventory read-model consumer restarting from committed offsets"
                )
                await asyncio.sleep(options.inventory_outbox_reconnect_delay_seconds)


if __name__ == "__main__":
    asyncio.run(main())
