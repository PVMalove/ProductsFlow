import asyncio
import os
import uuid
from contextlib import suppress
from datetime import UTC, datetime

import pytest
from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from messaging_kafka.outbox import (
    ORDER_COMPLETED,
    OrderKafkaDelivery,
    kafka_broker,
    open_producer,
)
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from infrastructure.db.product_sales import ProductSalesRow
from infrastructure.kafka.sales import kafka_sales_forever

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_kafka_delivery_projects_duplicates_once_and_routes_poison(
    db_engine: AsyncEngine,
) -> None:
    address = os.getenv("PRODUCTSFLOW_TEST_KAFKA_BROKER")
    if not address:
        pytest.skip(
            "PRODUCTSFLOW_TEST_KAFKA_BROKER is required for a real Kafka broker"
        )
    broker = kafka_broker(address, "", production=False, allow_plaintext=True)
    topic = "productsflow-test-catalog-sales-" + uuid.uuid4().hex
    dead_letters = topic + ".dlq.v1"
    admin = AIOKafkaAdminClient(**broker)
    sessions = async_sessionmaker(db_engine)
    await admin.start()
    try:
        await admin.create_topics(
            [NewTopic(name, 1, 1) for name in (topic, dead_letters)]
        )
        worker = asyncio.create_task(
            kafka_sales_forever(sessions, broker, topic, group_id=topic)
        )
        try:
            product_id, marker_id = uuid.uuid4(), uuid.uuid4()
            now = datetime.now(UTC)

            def completion(product: uuid.UUID, outbox_id: int) -> OutboxMessage:
                order_id = uuid.uuid4()
                return OutboxMessage(
                    id=outbox_id,
                    aggregate_type="Order",
                    aggregate_id=order_id,
                    event_type=ORDER_COMPLETED,
                    occurred_at=now,
                    payload={
                        "order_id": str(order_id),
                        "completed_at": now.isoformat(),
                        "items": [{"product_id": str(product), "quantity": 6}],
                    },
                )

            async with open_producer(broker) as producer:
                delivery = OrderKafkaDelivery(producer, topic)
                valid = completion(product_id, 1)
                await delivery(valid, 10)
                await delivery(valid, 10)
                await producer.send_and_wait(topic, b"malformed")
                await delivery(completion(marker_id, 2), 10)
            async with asyncio.timeout(25):
                async with AIOKafkaConsumer(
                    dead_letters, **broker, auto_offset_reset="earliest"
                ) as dlq:
                    rejected = await dlq.getone()
                assert rejected.value == b"malformed"
                assert dict(rejected.headers)["dlq-reason"] == b"invalid_sales_event"

                while True:
                    async with sessions() as session:
                        marker = await session.get(ProductSalesRow, marker_id)
                        if marker is not None:
                            projected = await session.get(ProductSalesRow, product_id)
                            assert projected is not None and projected.total_sold == 6
                            break
                    await asyncio.sleep(0.05)
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
    finally:
        await admin.delete_topics([topic, dead_letters])
        await admin.close()
