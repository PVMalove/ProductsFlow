from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aio_pika.abc import AbstractChannel
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from messaging_kafka.outbox import ORDER_COMPLETED
from messaging_rabbitmq.outbox import OutboxPublisher
from messaging_rabbitmq.topology import declare_topology
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.entity_configurations.models import OrderKafkaDeliveryModel
from infrastructure.db.kafka_outbox import publish_kafka_once

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_rabbit_delivery_continues_while_kafka_retries(
    channel: AbstractChannel,
    saga_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = saga_session_factory
    async with sessions.begin() as session:
        event = OutboxMessage(
            aggregate_type="Order",
            aggregate_id=uuid4(),
            event_type=ORDER_COMPLETED,
            payload={},
            occurred_at=datetime.now(UTC),
        )
        session.add(event)
        await session.flush()
        session.add(OrderKafkaDeliveryModel(outbox_id=event.id, legacy_event_id=True))

    async def unavailable(_event: OutboxMessage, _timeout: float, legacy: bool) -> None:
        assert legacy
        raise ConnectionError("test broker is offline")

    assert await publish_kafka_once(sessions, unavailable)
    assert not await publish_kafka_once(sessions, unavailable)

    queue = await declare_topology(
        channel,
        service_name="order-test-kafka-independence",
        routing_keys=(ORDER_COMPLETED,),
    )
    publisher = OutboxPublisher(
        sessions, await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    )
    await publisher.run_once()
    message = await queue.get(timeout=3)
    assert message is not None and message.message_id == str(event.id)
    await message.ack()

    async with sessions.begin() as session:
        rabbit = await session.get(OutboxMessage, event.id)
        kafka = await session.get(OrderKafkaDeliveryModel, event.id)
        assert rabbit is not None and rabbit.published_at is not None
        assert kafka is not None and kafka.delivered_at is None and kafka.attempts == 1
        kafka.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

    delivered: list[int] = []

    async def available(item: OutboxMessage, _timeout: float, legacy: bool) -> None:
        assert legacy
        delivered.append(item.id)

    assert await publish_kafka_once(sessions, available)
    assert not await publish_kafka_once(sessions, available)
    assert delivered == [event.id]
