import asyncio
import json
import os
from contextlib import suppress
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from aiokafka import AIOKafkaConsumer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from messaging_kafka.codec import KafkaEnvelope, dead_letter_topic, encode
from messaging_kafka.outbox import kafka_broker, open_producer
from order_contracts.saga import (
    ALLOCATED_EVENT_TYPE,
    AUTHORIZED_EVENT_TYPE,
    CAPTURED_EVENT_TYPE,
    RESERVED_EVENT_TYPE,
)
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from core.domain.entities.order import Order, OrderLine, OrderStatus
from hosts.saga_worker.kafka_replies import consume_kafka_replies
from infrastructure.db.order_repository import OrderRepository
from settings import Settings

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_kafka_replies_complete_checkout_and_commit_after_dlq(
    db_engine: AsyncEngine,
) -> None:
    address = os.getenv("PRODUCTSFLOW_TEST_KAFKA_BROKER")
    if not address:
        pytest.skip("A native Kafka broker is required")

    topic = "productsflow.order.test.replies." + uuid4().hex
    dlq = dead_letter_topic(topic)
    options = Settings(
        order_kafka_saga_replies_topic=topic,
        order_kafka_saga_replies_group=topic,
        order_kafka_bootstrap_servers=address,
        order_kafka_allow_plaintext=True,
    )
    broker = kafka_broker(address, "", production=False, allow_plaintext=True)
    sessions = async_sessionmaker(db_engine)
    now = datetime.now(UTC)
    product_id, payment_id = uuid4(), uuid4()
    order = Order.create(
        id=uuid4(),
        user_id=uuid4(),
        lines=[
            OrderLine(
                id=uuid4(), product_id=product_id, quantity=2, unit_price_kopecks=700
            )
        ],
        created_at=now,
    )
    order_id = order.id
    async with sessions.begin() as session:
        await OrderRepository(session).save(order)

    admin = AIOKafkaAdminClient(**broker)
    await admin.start()
    await admin.create_topics([NewTopic(name, 1, 1) for name in (topic, dlq)])
    worker = asyncio.create_task(consume_kafka_replies(sessions, options))
    try:
        async with open_producer(broker) as producer:
            await producer.send_and_wait(
                topic, b"malformed", key=str(order_id).encode()
            )
            for event_type, payload in (
                (RESERVED_EVENT_TYPE, {"confirmed_product_ids": [str(product_id)]}),
                (
                    AUTHORIZED_EVENT_TYPE,
                    {
                        "outcome": "authorized",
                        "payment_authorization_id": str(payment_id),
                    },
                ),
                (ALLOCATED_EVENT_TYPE, {}),
                (CAPTURED_EVENT_TYPE, {"payment_authorization_id": str(payment_id)}),
            ):
                wire = encode(
                    KafkaEnvelope(
                        uuid4(), event_type, str(order_id), json.dumps(payload), now
                    ),
                    aggregate_id_header="order-id",
                )
                for _ in range(2):
                    await producer.send_and_wait(
                        topic, wire.value, key=wire.key, headers=list(wire.headers)
                    )

        async with asyncio.timeout(25):
            async with AIOKafkaConsumer(
                dlq, **broker, auto_offset_reset="earliest"
            ) as consumer:
                bad_reply = await consumer.getone()
                assert bad_reply.value == b"malformed"

            partition = TopicPartition(topic, 0)
            while True:
                offsets = await admin.list_consumer_group_offsets(
                    topic, partitions=[partition]
                )
                if offsets.get(partition) and offsets[partition].offset == 9:
                    break
                if worker.done():
                    await worker
                await asyncio.sleep(0.05)

        async with sessions.begin() as session:
            restored = await OrderRepository(session).get_by_id(order_id)
            assert restored is not None and restored.status is OrderStatus.COMPLETED
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(OutboxMessage)
                    .where(
                        OutboxMessage.aggregate_id == order_id,
                        OutboxMessage.event_type == "order.completed.v1",
                    )
                )
                == 1
            )
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        await admin.delete_topics([topic, dlq])
        await admin.close()
