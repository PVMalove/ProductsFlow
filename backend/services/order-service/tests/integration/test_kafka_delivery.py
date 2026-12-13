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


@pytest.mark.parametrize("stale_send_fails", [False, True])
async def test_kafka_outbox_reclaims_expired_lease_and_fences_old_worker(
    saga_session_factory: async_sessionmaker[AsyncSession],
    stale_send_fails: bool,
) -> None:
    sessions = saga_session_factory
    aggregate_id = uuid4()
    async with sessions.begin() as session:
        item = OutboxMessage(
            aggregate_type="Order",
            aggregate_id=aggregate_id,
            event_type=ORDER_COMPLETED,
            payload={"order_id": str(aggregate_id)},
            occurred_at=datetime.now(UTC),
        )
        session.add(item)
        await session.flush()
        outbox_id = item.id
        session.add(OrderKafkaDeliveryModel(outbox_id=outbox_id))

    expire_on_commit_sessions = async_sessionmaker(sessions.kw["bind"])
    replacement_deliveries: list[int] = []
    replacement_delivered_at: list[datetime] = []

    async def replacement(event: OutboxMessage, _timeout: float, legacy: bool) -> None:
        assert not legacy
        assert event.payload == {"order_id": str(aggregate_id)}
        replacement_deliveries.append(event.id)

    async def original(event: OutboxMessage, _timeout: float, legacy: bool) -> None:
        assert event.id == outbox_id
        assert not legacy
        assert not await publish_kafka_once(sessions, replacement)
        async with sessions.begin() as session:
            # The callback can acquire the same row from a separate transaction.
            leased = await session.get(
                OrderKafkaDeliveryModel, outbox_id, with_for_update={"nowait": True}
            )
            assert leased is not None and leased.lease_token is not None
            leased.leased_until = datetime.now(UTC) - timedelta(seconds=1)
        assert await publish_kafka_once(sessions, replacement)
        async with sessions.begin() as session:
            delivered = await session.get(OrderKafkaDeliveryModel, outbox_id)
            assert delivered is not None and delivered.delivered_at is not None
            replacement_delivered_at.append(delivered.delivered_at)
        if stale_send_fails:
            raise TimeoutError("late acknowledgment from Kafka")

    assert await publish_kafka_once(expire_on_commit_sessions, original)
    assert replacement_deliveries == [outbox_id]
    async with sessions.begin() as session:
        saved = await session.get(OrderKafkaDeliveryModel, outbox_id)
        assert saved is not None
        assert [saved.delivered_at] == replacement_delivered_at
        assert saved.attempts == 0
        assert saved.lease_token is None and saved.leased_until is None
