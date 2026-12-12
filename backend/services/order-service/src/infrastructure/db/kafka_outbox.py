import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from kernel_platform.outbox.settings import DEFAULT_PUBLISH_TIMEOUT_SECONDS
from messaging_rabbitmq.outbox import compute_backoff
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.entity_configurations.models import OrderKafkaDeliveryModel

logger = logging.getLogger(__name__)


async def publish_kafka_once(
    sessions: async_sessionmaker[AsyncSession],
    send: Callable[[OutboxMessage, float, bool], Awaitable[None]],
) -> bool:
    async with sessions.begin() as session:
        item = (
            await session.execute(
                select(OrderKafkaDeliveryModel, OutboxMessage)
                .join(
                    OutboxMessage, OutboxMessage.id == OrderKafkaDeliveryModel.outbox_id
                )
                .where(
                    OrderKafkaDeliveryModel.delivered_at.is_(None),
                    OrderKafkaDeliveryModel.next_attempt_at <= func.now(),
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
        delivery, event = item
        try:
            await send(event, DEFAULT_PUBLISH_TIMEOUT_SECONDS, delivery.legacy_event_id)
        except ConnectionError, TimeoutError:
            delivery.attempts += 1
            delivery.next_attempt_at = datetime.now(UTC) + compute_backoff(
                delivery.attempts
            )
            logger.warning("Order Kafka publication retry for outbox %s", event.id)
        else:
            delivery.delivered_at = datetime.now(UTC)
        return True
