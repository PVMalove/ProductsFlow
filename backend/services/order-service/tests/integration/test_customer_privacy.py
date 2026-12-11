import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import aio_pika
import httpx
import pytest
from aio_pika.abc import AbstractChannel
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from kernel_platform.security import Actor, ActorRole
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.commands.apply_capture_result import (
    ApplyCaptureResultCommand,
    ApplyCaptureResultCommandHandler,
)
from core.application.commands.apply_reservation_release import (
    ApplyReservationReleaseCommand,
    ApplyReservationReleaseCommandHandler,
)
from core.application.commands.checkout import CheckoutCommand
from core.application.commands.confirmed_checkout import (
    CheckoutConfirmation,
    ConfirmedCheckoutHandler,
)
from core.application.ports import QuoteLine
from core.domain.entities.idempotency_key import IdempotencyKeyRecord
from core.domain.entities.order import (
    Order,
    OrderLine,
    OrderSagaStep,
    OrderStatus,
    ReleaseReason,
)
from hosts.saga_worker.commands.customer_event_handler import (
    build_customer_event_handler,
)
from infrastructure.amqp.reply_topology import declare_customer_deletion_queue
from infrastructure.db.cart_repository import CartRepository
from infrastructure.db.customer_privacy import SqlCustomerPrivacyRepository
from infrastructure.db.entity_configurations.models import (
    IdempotencyKeyModel,
    OrderSagaTransitionModel,
    ReservationOutboxModel,
)
from infrastructure.db.idempotency_key_repository import IdempotencyKeyRepository
from infrastructure.db.order_repository import OrderRepository
from infrastructure.db.saga_command_outbox_repository import SagaCommandOutboxRepository
from infrastructure.db.unit_of_work import SqlOrderServiceUnitOfWork
from tests.integration.fake_identity_client import FakeIdentityClient
from tests.unit.fake_catalog_client import FakeCatalogClient

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _new_order(
    customer: UUID,
    stage: OrderSagaStep,
    *,
    status: OrderStatus = OrderStatus.PENDING,
    authorization: UUID | None = None,
) -> Order:
    return Order.reconstitute(
        uuid4(),
        user_id=customer,
        status=status,
        saga_step=stage,
        lines=[OrderLine(uuid4(), uuid4(), 2, 1500)],
        failure_reason=None,
        created_at=datetime.now(UTC),
        payment_authorization_id=authorization,
    )


async def _publish_deletion(
    channel: AbstractChannel,
    sessions: async_sessionmaker[AsyncSession],
    customer: UUID,
    *,
    duplicates: bool = False,
) -> None:
    queue = await declare_customer_deletion_queue(channel)
    await queue.purge()
    exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    handler = build_customer_event_handler(sessions)
    facts = [(12, "user.deleted.v1")]
    if duplicates:
        facts.extend(
            [(12, "user.deleted.v1"), (5, "user.deleted.v1"), (4, "user.activated.v1")]
        )
    for version, kind in facts:
        await exchange.publish(
            aio_pika.Message(
                json.dumps({"user_id": str(customer)}).encode(),
                type=kind,
                message_id=str(version),
            ),
            routing_key=kind,
        )
        if kind != "user.deleted.v1":
            assert await queue.get(fail=False) is None
        else:
            delivery = await queue.get(timeout=5)
            async with delivery.process():
                await handler(delivery)


async def test_deletion_anonymizes_orders_and_compensates_only_before_capture(
    channel: AbstractChannel, saga_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    owner = uuid4()
    cancellable = _new_order(
        owner, OrderSagaStep.AWAITING_ALLOCATION, authorization=uuid4()
    )
    charging = _new_order(owner, OrderSagaStep.AWAITING_CAPTURE, authorization=uuid4())
    completed = _new_order(owner, OrderSagaStep.CAPTURED, status=OrderStatus.COMPLETED)
    foreign = _new_order(uuid4(), OrderSagaStep.AWAITING_RESERVATION)
    async with saga_session_factory.begin() as session:
        repo = OrderRepository(session)
        for order in (cancellable, charging, completed, foreign):
            await repo.save(order)
        await IdempotencyKeyRepository(session).save(
            IdempotencyKeyRecord(
                owner, "previous-checkout", "v2:test", completed.id, datetime.now(UTC)
            )
        )

    await _publish_deletion(channel, saga_session_factory, owner, duplicates=True)

    async with saga_session_factory.begin() as session:
        repo = OrderRepository(session)
        stored = [
            await repo.get_by_id(order.id)
            for order in (cancellable, charging, completed)
        ]
        assert all(order is not None for order in stored)
        cancelled, pending, saved_completed = stored
        assert (
            cancelled is not None
            and pending is not None
            and saved_completed is not None
        )
        assert cancelled.status is OrderStatus.CANCELLED
        assert cancelled.saga_step is OrderSagaStep.COMPENSATING
        assert pending.saga_step is OrderSagaStep.AWAITING_CAPTURE
        assert saved_completed.status is OrderStatus.COMPLETED
        assert saved_completed.lines == completed.lines
        assert [
            (order.user_id, order.anonymized_at)
            for order in (cancelled, pending, saved_completed)
        ] == [(None, cancelled.anonymized_at)] * 3
        assert cancelled.anonymized_at is not None
        unrelated = await repo.get_by_id(foreign.id)
        assert unrelated is not None and unrelated.user_id == foreign.user_id
        assert (
            await session.get(IdempotencyKeyModel, (owner, "previous-checkout")) is None
        )
        commands = await session.execute(
            select(
                ReservationOutboxModel.order_id, ReservationOutboxModel.command_type
            ).where(
                ReservationOutboxModel.order_id.in_(
                    [cancellable.id, charging.id, completed.id]
                )
            )
        )
        assert sorted(commands.tuples()) == [
            (cancellable.id, "inventory.release.v1"),
            (cancellable.id, "payment.void.v1"),
        ]

        await ApplyReservationReleaseCommandHandler(
            repo, CartRepository(session), SagaCommandOutboxRepository(session)
        ).execute(ApplyReservationReleaseCommand(cancellable.id, ReleaseReason.MANUAL))
        assert await CartRepository(session).get_for_user(owner) is None
        assert charging.payment_authorization_id is not None
        await ApplyCaptureResultCommandHandler(repo, lambda: datetime.now(UTC)).execute(
            ApplyCaptureResultCommand(
                charging.id, charging.payment_authorization_id, uuid4()
            )
        )
        await session.flush()
        finished = await repo.get_by_id(charging.id)
        assert finished is not None
        assert finished.status is OrderStatus.COMPLETED and finished.user_id is None
        event = await session.scalar(
            select(OutboxMessage).where(OutboxMessage.aggregate_id == charging.id)
        )
        assert event is not None and event.event_type == "order.completed.v1"
        assert set(event.payload) == {
            "order_id",
            "correlation_id",
            "causation_id",
            "completed_at",
            "items",
        }
        assert str(owner) not in json.dumps(event.payload)
        history = list(
            await session.scalars(
                select(OrderSagaTransitionModel.status)
                .where(OrderSagaTransitionModel.order_id == cancellable.id)
                .order_by(OrderSagaTransitionModel.id)
            )
        )
        assert history == ["pending", "cancelled", "cancelled"]


async def test_only_active_admin_can_read_the_anonymized_order(
    cart_client: httpx.AsyncClient,
    db_session: AsyncSession,
    identity_client: FakeIdentityClient,
) -> None:
    owner = uuid4()
    order = _new_order(owner, OrderSagaStep.CAPTURED, status=OrderStatus.COMPLETED)
    order.anonymize(at=datetime.now(UTC))
    await OrderRepository(db_session).save(order)
    await db_session.commit()
    identity_client.register("owner", user_id=owner)
    identity_client.register("admin", user_id=uuid4(), role="admin")
    identity_client.register(
        "inactive-admin", user_id=uuid4(), role="admin", is_active=False
    )
    for token, expected in (("owner", 404), ("admin", 200), ("inactive-admin", 403)):
        response = await cart_client.get(
            f"/api/v1/orders/{order.id}", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == expected
        if expected == 200:
            assert set(response.json()["data"]) == {
                "id",
                "status",
                "failure_reason",
                "lines",
                "created_at",
            }
            assert str(owner) not in response.text
    denied = await cart_client.post(
        f"/api/v1/orders/{order.id}/cancel", headers={"Authorization": "Bearer admin"}
    )
    assert denied.status_code == 403


async def test_deleted_customer_cannot_checkout_even_with_active_auth_snapshot(
    cart_client: httpx.AsyncClient,
    db_session: AsyncSession,
    identity_client: FakeIdentityClient,
) -> None:
    owner = uuid4()
    identity_client.register("owner", user_id=owner)
    assert await SqlCustomerPrivacyRepository(db_session).record_deletion(owner)
    await db_session.commit()

    denied = await cart_client.post(
        "/api/v1/checkout",
        headers={"Authorization": "Bearer owner", "Idempotency-Key": str(uuid4())},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "checkout_customer_deleted"


async def test_checkout_waits_for_the_transaction_recording_deletion(
    db_engine: AsyncEngine,
) -> None:
    sessions = async_sessionmaker(db_engine)
    owner = uuid4()
    waiting = asyncio.Event()

    async def can_checkout() -> bool:
        async with sessions.begin() as session:
            waiting.set()
            return await SqlCustomerPrivacyRepository(session).allow_checkout(owner)

    async with sessions.begin() as session:
        assert await SqlCustomerPrivacyRepository(session).record_deletion(owner)
        checkout = asyncio.create_task(can_checkout())
        await waiting.wait()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(checkout), timeout=0.05)
    assert await asyncio.wait_for(checkout, timeout=5) is False


async def test_confirmed_checkout_checks_deletion_again_after_quote(
    cart_client: httpx.AsyncClient,
    db_session: AsyncSession,
    identity_client: FakeIdentityClient,
    catalog_client: FakeCatalogClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = uuid4()
    identity_client.register("owner", user_id=owner)
    headers = {"Authorization": "Bearer owner"}
    added = await cart_client.post(
        "/api/v1/cart/lines",
        headers=headers,
        json={"product_id": str(uuid4()), "quantity": 1},
    )
    assert added.status_code == 201
    cart = await CartRepository(db_session).get_for_user(owner)
    assert cart is not None
    await db_session.rollback()
    get_quotes = catalog_client.get_quotes

    async def delete_during_quote(
        items: Sequence[tuple[UUID, int]], *, bearer_token: str
    ) -> list[QuoteLine] | None:
        quotes = await get_quotes(items, bearer_token=bearer_token)
        assert await SqlCustomerPrivacyRepository(db_session).record_deletion(owner)
        await db_session.commit()
        return quotes

    monkeypatch.setattr(catalog_client, "get_quotes", delete_during_quote)
    key = uuid4()
    result = await ConfirmedCheckoutHandler(
        SqlOrderServiceUnitOfWork(db_session), catalog_client, lambda: datetime.now(UTC)
    ).execute(
        CheckoutCommand(Actor(owner, ActorRole.USER), str(key), "owner"),
        CheckoutConfirmation(cart.version, 1000, "success"),
    )
    assert result.is_err and result.error.code == "checkout_customer_deleted"
    assert await db_session.get(IdempotencyKeyModel, (owner, str(key))) is None
