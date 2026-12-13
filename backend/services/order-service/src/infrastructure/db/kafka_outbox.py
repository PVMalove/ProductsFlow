import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import uuid4

from kernel_platform.outbox.settings import (
    DEFAULT_PUBLISH_TIMEOUT_SECONDS,
    compute_backoff,
)
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.entity_configurations.models import OrderKafkaDeliveryModel

logger = logging.getLogger(__name__)

_LEASE_DURATION = timedelta(seconds=DEFAULT_PUBLISH_TIMEOUT_SECONDS + 30)


async def publish_kafka_once(
    sessions: async_sessionmaker[AsyncSession],
    send: Callable[[OutboxMessage, float, bool], Awaitable[None]],
) -> bool:
    lease_token = uuid4()
    async with sessions.begin() as session:
        item = (
            await session.execute(
                select(OrderKafkaDeliveryModel, OutboxMessage, func.now())
                .join(
                    OutboxMessage, OutboxMessage.id == OrderKafkaDeliveryModel.outbox_id
                )
                .where(
                    OrderKafkaDeliveryModel.delivered_at.is_(None),
                    OrderKafkaDeliveryModel.next_attempt_at <= func.now(),
                    or_(
                        OrderKafkaDeliveryModel.leased_until.is_(None),
                        OrderKafkaDeliveryModel.leased_until <= func.now(),
                    ),
                )
                .order_by(
                    OrderKafkaDeliveryModel.next_attempt_at,
                    OrderKafkaDeliveryModel.outbox_id,
                )
                .limit(1)
                .with_for_update(of=OrderKafkaDeliveryModel, skip_locked=True)
            )
        ).one_or_none()
        if item is None:
            return False
        delivery, event, now = item
        delivery.lease_token = lease_token
        delivery.leased_until = now + _LEASE_DURATION
        attempts, legacy_event_id = delivery.attempts, delivery.legacy_event_id
        session.expunge(event)

    complete = (
        update(OrderKafkaDeliveryModel)
        .where(
            OrderKafkaDeliveryModel.outbox_id == event.id,
            OrderKafkaDeliveryModel.lease_token == lease_token,
        )
        .values(lease_token=None, leased_until=None)
        .returning(OrderKafkaDeliveryModel.outbox_id)
    )
    try:
        await send(event, DEFAULT_PUBLISH_TIMEOUT_SECONDS, legacy_event_id)
    except ConnectionError, TimeoutError:
        attempts += 1
        async with sessions.begin() as session:
            retried = await session.scalar(
                complete.values(
                    attempts=attempts,
                    next_attempt_at=func.now() + compute_backoff(attempts),
                )
            )
        if retried is not None:
            logger.warning("Order Kafka publication retry for outbox %s", event.id)
    else:
        async with sessions.begin() as session:
            await session.execute(complete.values(delivered_at=func.now()))
    return True
