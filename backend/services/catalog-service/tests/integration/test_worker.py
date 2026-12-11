import asyncio
import json
import uuid

import aio_pika
import pytest
import pytest_asyncio
from aio_pika import ExchangeType
from aio_pika.abc import AbstractChannel
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from kernel_platform.owner_barrier import (
    CONFIRMATION_EVENT,
    REQUEST_EVENT,
    REQUEST_QUEUE,
    OwnerBarrier,
    OwnerBarrierProof,
)
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.topology import declare_topology
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from hosts.owner_barrier_worker import commit_owner_barrier
from hosts.owner_worker import build_user_event_handler
from infrastructure.db.owner_read_model import OwnerReadModelRow
from infrastructure.db.processed_messages import ProcessedMessage

pytestmark = pytest.mark.asyncio(loop_scope="session")

SERVICE_NAME = "catalog"
USER_EVENTS_QUEUE = "catalog.user-events"


@pytest_asyncio.fixture(loop_scope="session")
async def worker_session_factory(
    db_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    async with db_engine.begin() as connection:
        await connection.execute(text("TRUNCATE processed_messages, owner_read_model"))
    return async_sessionmaker(db_engine, expire_on_commit=False)


async def _publish_user_event(
    channel: AbstractChannel,
    *,
    message_id: int,
    event_type: str,
    user_id: uuid.UUID,
    role: str | None = None,
    is_active: bool | None = None,
) -> None:
    exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    await exchange.publish(
        aio_pika.Message(
            body=json.dumps(
                {
                    "user_id": str(user_id),
                    **({"role": role} if role is not None else {}),
                    **({"is_active": is_active} if is_active is not None else {}),
                }
            ).encode(),
            message_id=str(message_id),
            type=event_type,
        ),
        routing_key=event_type,
    )


async def _wait_for_owner(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    *,
    version: int,
) -> OwnerReadModelRow:
    async def _find() -> OwnerReadModelRow | None:
        async with session_factory() as session:
            return await session.get(OwnerReadModelRow, user_id)

    for _ in range(100):
        row = await _find()
        if row is not None and row.last_applied_outbox_id >= version:
            return row
        await asyncio.sleep(0.05)
    raise AssertionError(f"owner_read_model was not updated to version {version}")


async def test_worker_syncs_user_events_idempotently_and_by_version(
    channel: AbstractChannel,
    worker_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await channel.declare_exchange(
        EVENTS_EXCHANGE_NAME, ExchangeType.TOPIC, durable=True
    )
    queue = await declare_topology(channel, service_name=SERVICE_NAME)
    await queue.purge()
    handler = build_user_event_handler(worker_session_factory)
    consumer_tag = await consume(queue, handler, prefetch_count=1)
    user_id = uuid.uuid4()

    try:
        for message_id, event_type, role, is_active in (
            (101, "user.registered.v1", None, None),
            (102, "user.activated.v1", None, None),
            (103, "user.deactivated.v1", None, None),
            (104, "user.role_changed.v1", "admin", None),
        ):
            await _publish_user_event(
                channel,
                message_id=message_id,
                event_type=event_type,
                user_id=user_id,
                role=role,
                is_active=is_active,
            )

        owner = await _wait_for_owner(worker_session_factory, user_id, version=104)
        assert owner.role == "admin"
        assert owner.is_active is False
        assert owner.last_applied_outbox_id == 104

        await _publish_user_event(
            channel,
            message_id=104,
            event_type="user.role_changed.v1",
            user_id=user_id,
            role="user",
        )
        await _publish_user_event(
            channel,
            message_id=99,
            event_type="user.activated.v1",
            user_id=user_id,
        )
        await asyncio.sleep(0.2)

        async with worker_session_factory() as session:
            stored_owner = await session.get(OwnerReadModelRow, user_id)
            processed_count = await session.scalar(
                select(func.count())
                .select_from(ProcessedMessage)
                .where(ProcessedMessage.message_id.in_([99, 101, 102, 103, 104]))
            )

        assert stored_owner is not None
        assert stored_owner.role == "admin"
        assert stored_owner.is_active is False
        assert stored_owner.last_applied_outbox_id == 104
        assert processed_count == 5
    finally:
        await queue.cancel(consumer_tag)


async def test_worker_hides_deleted_owner_and_ignores_older_activation(
    channel: AbstractChannel,
    worker_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    queue = await declare_topology(channel, service_name=SERVICE_NAME)
    handler = build_user_event_handler(worker_session_factory)
    consumer_tag = await consume(queue, handler, prefetch_count=1)
    user_id = uuid.uuid4()

    try:
        await _publish_user_event(
            channel,
            message_id=200,
            event_type="user.registered.v1",
            user_id=user_id,
        )
        owner = await _wait_for_owner(worker_session_factory, user_id, version=200)
        assert owner.is_active

        await _publish_user_event(
            channel,
            message_id=202,
            event_type="user.deleted.v1",
            user_id=user_id,
        )
        await _publish_user_event(
            channel,
            message_id=201,
            event_type="user.activated.v1",
            user_id=user_id,
        )
        # This final sparse event confirms the older activation was delivered.
        await _publish_user_event(
            channel,
            message_id=203,
            event_type="user.role_changed.v1",
            user_id=user_id,
            role="user",
        )
        owner = await _wait_for_owner(worker_session_factory, user_id, version=203)
        assert owner.is_active is False
    finally:
        await queue.cancel(consumer_tag)


async def test_owner_barrier_signs_only_committed_inactive_states(
    channel: AbstractChannel,
    worker_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    queue = await declare_topology(
        channel,
        service_name="catalog-owner-barrier",
        queue_name=REQUEST_QUEUE,
        routing_keys=(REQUEST_EVENT,),
    )
    await queue.purge()
    exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    proof = OwnerBarrierProof(b"a" * 32)
    blocked = uuid.uuid4()
    reactivated = uuid.uuid4()
    operation_id = uuid.uuid4()
    async with worker_session_factory.begin() as session:
        session.add(
            OwnerReadModelRow(
                user_id=reactivated,
                role="user",
                is_active=True,
                last_applied_outbox_id=500,
            )
        )

    for owner in (blocked, blocked, reactivated):
        version = 401 if owner == blocked else 402
        await exchange.publish(
            aio_pika.Message(
                body=json.dumps(
                    {"user_id": str(owner), "operation_id": str(operation_id)}
                ).encode(),
                message_id=str(version),
                type=REQUEST_EVENT,
            ),
            routing_key=REQUEST_EVENT,
        )
        message = await queue.get(timeout=3)
        assert message is not None
        async with message.process():
            await commit_owner_barrier(worker_session_factory, proof, message)

    async with worker_session_factory() as session:
        row = await session.get(OwnerReadModelRow, blocked)
        assert row is not None and not row.is_active
        active = await session.get(OwnerReadModelRow, reactivated)
        assert active is not None and active.is_active
        confirmations = (
            await session.scalars(
                select(OutboxMessage).where(
                    OutboxMessage.event_type == CONFIRMATION_EVENT,
                    OutboxMessage.aggregate_id.in_((blocked, reactivated)),
                )
            )
        ).all()
    assert len(confirmations) == 1
    payload = confirmations[0].payload
    assert proof.verify(OwnerBarrier(blocked, operation_id, 401), payload["proof"])
