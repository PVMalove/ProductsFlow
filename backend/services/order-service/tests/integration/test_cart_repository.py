"""Repository round-trip + Alembic-миграция (issue #369 base + issue #372
orders/reservation_outbox/lock columns, Seams for TDD #5/#9): полная история
миграций прогоняется целиком, не по одной ревизии — diff против
`Base.metadata` имеет смысл только относительно ГОЛОВЫ истории (тот же приём,
что inventory-service's `test_inventory_repository.py` уже установил при
добавлении своей второй ревизии, issue #370)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from runpy import run_path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from persistence_postgres.outbox.listener import OutboxListener, to_asyncpg_dsn
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import Connection, delete, insert, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from core.container import COMMAND_WAKEUP_CHANNEL
from core.domain.entities.cart import Cart
from infrastructure.db.cart_repository import CartRepository
from infrastructure.db.entity_configurations import models as _models
from infrastructure.db.entity_configurations.models import (
    CartModel,
    OrderKafkaDeliveryModel,
    ReservationOutboxModel,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")

_VERSIONS_DIR = Path(__file__).parents[2] / "src/infrastructure/db/alembic/versions"
_BASE_REVISION = run_path(str(_VERSIONS_DIR / "58907723bd17_carts_and_cart_lines.py"))
_CHECKOUT_REVISION = run_path(
    str(_VERSIONS_DIR / "301b0587179e_orders_reservation_outbox_and_cart_.py")
)
_AUTHORIZATION_REVISION = run_path(
    str(_VERSIONS_DIR / "3230339cab9b_order_authorization_and_compensation.py")
)
_SAGA_TRANSITIONS_REVISION = run_path(
    str(_VERSIONS_DIR / "b1c564e8cc23_order_saga_transitions.py")
)
_DOMAIN_OUTBOX_REVISION = run_path(
    str(_VERSIONS_DIR / "225840d6a75f_order_domain_outbox.py")
)
_SAGA_DEADLINES_REVISION = run_path(
    str(_VERSIONS_DIR / "0e36b15a4f29_order_saga_deadlines.py")
)
_COMPLETED_ITEMS_REVISION = run_path(
    str(_VERSIONS_DIR / "3896a281cecf_completed_order_items.py")
)
_WAKEUP_REVISION = run_path(str(_VERSIONS_DIR / "cc5888a3d04e_order_outbox_wakeup.py"))
_CART_VERSION_REVISION = run_path(str(_VERSIONS_DIR / "92d2ae7a155c_cart_version.py"))
_PAYMENT_METHOD_REVISION = run_path(
    str(_VERSIONS_DIR / "240412c5d0e1_checkout_payment_method.py")
)
_KAFKA_REVISION = run_path(str(_VERSIONS_DIR / "fe1ccf225460_kafka_delivery.py"))
_KAFKA_EVENT_IDS_REVISION = run_path(
    str(_VERSIONS_DIR / "c9782a5e9061_kafka_event_ids.py")
)
_KAFKA_LEASES_REVISION = run_path(
    str(_VERSIONS_DIR / "a1f6d92be047_kafka_delivery_leases.py")
)
_CUSTOMER_ANONYMIZATION_REVISION = run_path(
    str(_VERSIONS_DIR / "b3c6a3488a70_customer_anonymization.py")
)
_TABLES = ("cart_lines", "carts")
_CHECKOUT_TABLES = (
    "orders",
    "order_lines",
    "idempotency_keys",
    "reservation_outbox",
    "processed_messages",
)
_SAGA_TRANSITIONS_TABLES = ("order_saga_transitions",)
_DOMAIN_OUTBOX_TABLES = ("order_kafka_delivery", "outbox_messages", "inbox_messages")
_ALL_TABLES = (
    "deleted_customers",
    *_DOMAIN_OUTBOX_TABLES,
    *_SAGA_TRANSITIONS_TABLES,
    *_CHECKOUT_TABLES,
    *_TABLES,
)


def _run(revision: dict[str, Any], connection: Connection, action: str) -> None:
    migration_context = MigrationContext.configure(connection)
    with Operations.context(migration_context):
        revision[action]()


def _diff_against_orm_metadata(connection: Connection) -> list[Any]:
    migration_context = MigrationContext.configure(connection)
    return compare_metadata(migration_context, _models.Base.metadata)


def _carts_pk_columns(connection: Connection) -> list[str]:
    return inspect(connection).get_pk_constraint("carts")["constrained_columns"]


def _idempotency_keys_pk_columns(connection: Connection) -> list[str]:
    return inspect(connection).get_pk_constraint("idempotency_keys")[
        "constrained_columns"
    ]


def _order_lines_foreign_keys(connection: Connection) -> list[Any]:
    return inspect(connection).get_foreign_keys("order_lines")


def _saga_transitions_foreign_keys(connection: Connection) -> list[Any]:
    return inspect(connection).get_foreign_keys("order_saga_transitions")


def _processed_messages_pk_columns(connection: Connection) -> list[str]:
    return inspect(connection).get_pk_constraint("processed_messages")[
        "constrained_columns"
    ]


async def test_alembic_upgrade_to_head_matches_orm_metadata_and_downgrade_reverts(
    db_engine: AsyncEngine,
) -> None:
    # upgrade/diff/downgrade внутри ОДНОЙ транзакции, откатываемой в конце —
    # так этот тест не мутирует персистентное состояние, которое видят другие
    # интеграционные тесты в той же session-scoped `_schema` (issue #369).
    async with db_engine.connect() as connection:
        await connection.begin()
        try:
            for table in _ALL_TABLES:
                await connection.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))

            await connection.run_sync(
                lambda conn: _run(_BASE_REVISION, conn, "upgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_CHECKOUT_REVISION, conn, "upgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_AUTHORIZATION_REVISION, conn, "upgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_SAGA_TRANSITIONS_REVISION, conn, "upgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_DOMAIN_OUTBOX_REVISION, conn, "upgrade")
            )

            created_at = datetime(2026, 1, 1, tzinfo=UTC)
            last_transition_at = created_at + timedelta(seconds=45)
            pending = uuid.uuid4()
            without_history = uuid.uuid4()
            completed = uuid.uuid4()
            orders = _models.OrderModel.__table__
            customer_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO orders (id, user_id, status, saga_step, created_at) "
                    "VALUES (:id, :user_id, :status, :saga_step, :created_at)"
                ),
                [
                    {
                        "id": order_id,
                        "user_id": customer_id,
                        "status": status,
                        "saga_step": step,
                        "created_at": created_at,
                    }
                    for order_id, status, step in (
                        (pending, "pending", "awaiting_capture"),
                        (without_history, "pending", "awaiting_reservation"),
                        (completed, "completed", "captured"),
                    )
                ],
            )
            await connection.execute(
                insert(_models.OrderSagaTransitionModel).values(
                    order_id=pending,
                    status="pending",
                    saga_step="awaiting_capture",
                    occurred_at=last_transition_at,
                )
            )
            await connection.run_sync(
                lambda conn: _run(_SAGA_DEADLINES_REVISION, conn, "upgrade")
            )
            deadlines = await connection.execute(
                select(orders.c.id, orders.c.saga_deadline_at)
            )
            assert dict(deadlines.tuples().all()) == {
                pending: last_transition_at + timedelta(minutes=3),
                without_history: created_at + timedelta(minutes=3),
                completed: None,
            }

            pk_columns = await connection.run_sync(_carts_pk_columns)
            assert pk_columns == ["id"]
            idempotency_keys_pk = await connection.run_sync(
                _idempotency_keys_pk_columns
            )
            assert set(idempotency_keys_pk) == {"user_id", "key"}
            order_lines_fks = await connection.run_sync(_order_lines_foreign_keys)
            assert any(
                fk["referred_table"] == "orders"
                and fk["constrained_columns"] == ["order_id"]
                for fk in order_lines_fks
            )
            # issue #375, D4: ключ inbox — по producer'у.
            processed_messages_pk = await connection.run_sync(
                _processed_messages_pk_columns
            )
            assert set(processed_messages_pk) == {"source", "message_id"}
            # issue #376, D5: журнал Saga удаляется вместе с Order.
            saga_transitions_fks = await connection.run_sync(
                _saga_transitions_foreign_keys
            )
            assert any(
                fk["referred_table"] == "orders"
                and fk["constrained_columns"] == ["order_id"]
                and fk["options"].get("ondelete") == "CASCADE"
                for fk in saga_transitions_fks
            )

            sold_product = uuid.uuid4()
            await connection.execute(
                insert(_models.OrderLineModel).values(
                    id=uuid.uuid4(),
                    order_id=completed,
                    product_id=sold_product,
                    quantity=3,
                    unit_price_kopecks=100,
                )
            )
            outbox = _models.Base.metadata.tables["outbox_messages"]
            await connection.execute(
                insert(outbox).values(
                    aggregate_type="Order",
                    aggregate_id=completed,
                    event_type="order.completed.v1",
                    payload={"order_id": str(completed)},
                    occurred_at=created_at,
                )
            )
            await connection.run_sync(
                lambda conn: _run(_COMPLETED_ITEMS_REVISION, conn, "upgrade")
            )
            event_payload = await connection.scalar(select(outbox.c.payload))
            assert event_payload is not None
            assert event_payload["items"] == [
                {"product_id": str(sold_product), "quantity": 3}
            ]
            await connection.run_sync(
                lambda conn: _run(_WAKEUP_REVISION, conn, "upgrade")
            )
            existing_cart_id = uuid.uuid4()
            await connection.execute(
                text("INSERT INTO carts (id, user_id) VALUES (:id, :user_id)"),
                {"id": existing_cart_id, "user_id": uuid.uuid4()},
            )
            await connection.run_sync(
                lambda conn: _run(_CART_VERSION_REVISION, conn, "upgrade")
            )
            version = await connection.scalar(
                select(CartModel.version).where(CartModel.id == existing_cart_id)
            )
            assert isinstance(version, uuid.UUID)
            await connection.run_sync(
                lambda conn: _run(_PAYMENT_METHOD_REVISION, conn, "upgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_KAFKA_REVISION, conn, "upgrade")
            )
            existing_message_id = await connection.scalar(select(outbox.c.id))
            queued_id = await connection.scalar(
                select(OrderKafkaDeliveryModel.outbox_id)
            )
            assert queued_id == existing_message_id

            new_message_id = await connection.scalar(
                insert(outbox)
                .values(
                    aggregate_type="Order",
                    aggregate_id=uuid.uuid4(),
                    event_type="order.completed.v1",
                    payload={},
                    occurred_at=created_at,
                )
                .returning(outbox.c.id)
            )
            queued_ids = await connection.scalars(
                select(OrderKafkaDeliveryModel.outbox_id)
            )
            assert set(queued_ids) == {existing_message_id, new_message_id}
            await connection.run_sync(
                lambda conn: _run(_CUSTOMER_ANONYMIZATION_REVISION, conn, "upgrade")
            )
            customers = await connection.scalars(select(orders.c.customer_id))
            assert customers.all() == [customer_id] * 3
            assert all(
                value is None
                for value in await connection.scalars(select(orders.c.anonymized_at))
            )
            await connection.run_sync(
                lambda conn: _run(_KAFKA_EVENT_IDS_REVISION, conn, "upgrade")
            )
            assert (
                await connection.scalar(
                    select(OrderKafkaDeliveryModel.legacy_event_id).where(
                        OrderKafkaDeliveryModel.outbox_id == existing_message_id
                    )
                )
                is True
            )
            next_message_id = await connection.scalar(
                insert(outbox)
                .values(
                    aggregate_type="Order",
                    aggregate_id=uuid.uuid4(),
                    event_type="order.completed.v1",
                    payload={},
                    occurred_at=created_at,
                )
                .returning(outbox.c.id)
            )
            assert (
                await connection.scalar(
                    select(OrderKafkaDeliveryModel.legacy_event_id).where(
                        OrderKafkaDeliveryModel.outbox_id == next_message_id
                    )
                )
                is False
            )
            await connection.run_sync(
                lambda conn: _run(_KAFKA_LEASES_REVISION, conn, "upgrade")
            )
            deliveries = await connection.execute(
                select(
                    OrderKafkaDeliveryModel.outbox_id,
                    OrderKafkaDeliveryModel.legacy_event_id,
                    OrderKafkaDeliveryModel.lease_token,
                    OrderKafkaDeliveryModel.leased_until,
                )
            )
            assert set(deliveries.tuples()) == {
                (existing_message_id, True, None, None),
                (new_message_id, True, None, None),
                (next_message_id, False, None, None),
            }
            diffs = await connection.run_sync(_diff_against_orm_metadata)
            assert diffs == []

            await connection.run_sync(
                lambda conn: _run(_KAFKA_LEASES_REVISION, conn, "downgrade")
            )
            assert set(
                await connection.scalars(select(OrderKafkaDeliveryModel.outbox_id))
            ) == {
                existing_message_id,
                new_message_id,
                next_message_id,
            }
            await connection.run_sync(
                lambda conn: _run(_KAFKA_EVENT_IDS_REVISION, conn, "downgrade")
            )
            async with connection.begin_nested() as rollback_probe:
                await connection.execute(
                    text(
                        "UPDATE orders SET customer_id = NULL, anonymized_at = :at "
                        "WHERE id = :id"
                    ),
                    {"at": created_at, "id": completed},
                )
                with pytest.raises(IntegrityError):
                    await connection.run_sync(
                        lambda conn: _run(
                            _CUSTOMER_ANONYMIZATION_REVISION, conn, "downgrade"
                        )
                    )
                await rollback_probe.rollback()
            await connection.run_sync(
                lambda conn: _run(_CUSTOMER_ANONYMIZATION_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_KAFKA_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_PAYMENT_METHOD_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_CART_VERSION_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_WAKEUP_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_COMPLETED_ITEMS_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_SAGA_DEADLINES_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_DOMAIN_OUTBOX_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_SAGA_TRANSITIONS_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_AUTHORIZATION_REVISION, conn, "downgrade")
            )
            assert await connection.run_sync(_processed_messages_pk_columns) == [
                "message_id"
            ]
            await connection.run_sync(
                lambda conn: _run(_CHECKOUT_REVISION, conn, "downgrade")
            )
            await connection.run_sync(
                lambda conn: _run(_BASE_REVISION, conn, "downgrade")
            )

            remaining_tables = await connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = ANY(:tables)"
                ),
                {"tables": list(_ALL_TABLES)},
            )
            assert remaining_tables == 0
        finally:
            await connection.rollback()


async def test_get_or_create_creates_a_cart_for_a_new_user(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)
    user_id = uuid.uuid4()

    cart = await repo.get_or_create_for_user(user_id)
    await db_session.flush()

    assert cart.user_id == user_id
    assert cart.lines == []


async def test_get_or_create_is_idempotent_for_the_same_user(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)
    user_id = uuid.uuid4()

    first = await repo.get_or_create_for_user(user_id)
    await db_session.flush()
    second = await repo.get_or_create_for_user(user_id)
    await db_session.flush()

    assert first.id.value == second.id.value
    row_count = await db_session.scalar(
        select(CartModel).where(CartModel.user_id == user_id).exists().select()
    )
    assert row_count is True


async def test_get_for_user_returns_none_when_no_cart_exists(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)

    cart = await repo.get_for_user(uuid.uuid4())

    assert cart is None


async def test_save_persists_added_line_and_round_trips(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)
    user_id = uuid.uuid4()
    cart = await repo.get_or_create_for_user(user_id)
    initial_version = cart.version
    product_id = uuid.uuid4()
    result = cart.add_line(
        line_id=uuid.uuid4(), product_id=product_id, quantity=3, now=datetime.now(UTC)
    )
    assert result.is_ok

    await repo.save(cart)
    await db_session.flush()

    fetched = await repo.get_for_user(user_id)
    assert fetched is not None
    assert fetched.version == cart.version != initial_version
    unchanged = fetched.update_line_quantity(line_id=result.value.id, quantity=3)
    assert unchanged.is_ok
    assert fetched.version == cart.version
    assert len(fetched.lines) == 1
    assert fetched.lines[0].product_id == product_id
    assert fetched.lines[0].quantity == 3


async def test_save_removes_a_deleted_line(db_session: AsyncSession) -> None:
    repo = CartRepository(db_session)
    user_id = uuid.uuid4()
    cart = await repo.get_or_create_for_user(user_id)
    add_result = cart.add_line(
        line_id=uuid.uuid4(), product_id=uuid.uuid4(), quantity=1, now=datetime.now(UTC)
    )
    line_id = add_result.value.id
    await repo.save(cart)
    await db_session.flush()

    cart.remove_line(line_id=line_id)
    await repo.save(cart)
    await db_session.flush()

    fetched = await repo.get_for_user(user_id)
    assert fetched is not None
    assert fetched.lines == []


async def test_get_line_owner_returns_none_for_unknown_line_id(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)

    owner = await repo.get_line_owner(uuid.uuid4())

    assert owner is None


async def test_get_line_owner_returns_the_owning_cart(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)
    user_id = uuid.uuid4()
    cart = await repo.get_or_create_for_user(user_id)
    add_result = cart.add_line(
        line_id=uuid.uuid4(), product_id=uuid.uuid4(), quantity=1, now=datetime.now(UTC)
    )
    line_id = add_result.value.id
    await repo.save(cart)
    await db_session.flush()

    owner = await repo.get_line_owner(line_id)

    assert owner is not None
    assert owner.user_id == user_id
    assert len(owner.lines) == 1


async def test_get_or_create_concurrent_calls_create_exactly_one_cart_row(
    db_engine: AsyncEngine,
) -> None:
    """D3 TOCTOU: две параллельные первые `AddCartLine` для одного и того же
    `user_id` не должны создать две строки `carts` — `ON CONFLICT(user_id) DO
    NOTHING` + повторное чтение закрывает гонку. Использует отдельные
    реальные соединения/транзакции (не savepoint-`db_session`), чтобы гонка
    была настоящей; создаёт свою строку с одноразовым `user_id` и подчищает
    её за собой, не полагаясь на session-scoped rollback схемы."""
    user_id = uuid.uuid4()
    sessionmaker = async_sessionmaker(db_engine, expire_on_commit=False)

    async def _get_or_create() -> Cart:
        # Own session -> own real connection/transaction from the pool (not
        # the shared savepoint-`db_session`) so the race is a genuine
        # concurrent commit, not two savepoints on one connection.
        async with sessionmaker() as session:
            repo = CartRepository(session)
            cart = await repo.get_or_create_for_user(user_id)
            await session.commit()
            return cart

    try:
        first, second = await asyncio.gather(_get_or_create(), _get_or_create())

        assert first.id.value == second.id.value

        async with db_engine.connect() as connection:
            count = await connection.scalar(
                text("SELECT count(*) FROM carts WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
            assert count == 1
    finally:
        async with db_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM carts WHERE user_id = :user_id"), {"user_id": user_id}
            )


async def test_lock_for_checkout_round_trips_locked_by_order_id(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)
    user_id = uuid.uuid4()
    cart = await repo.get_or_create_for_user(user_id)
    cart.add_line(
        line_id=uuid.uuid4(), product_id=uuid.uuid4(), quantity=1, now=datetime.now(UTC)
    )
    order_id = uuid.uuid4()
    cart.lock_for_checkout(order_id=order_id)
    await repo.save(cart)
    await db_session.flush()

    fetched = await repo.get_locked_for_user(user_id)

    assert fetched is not None
    assert fetched.lines[0].locked_by_order_id == order_id


async def test_get_locked_by_order_finds_the_owning_cart(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)
    user_id = uuid.uuid4()
    cart = await repo.get_or_create_for_user(user_id)
    cart.add_line(
        line_id=uuid.uuid4(), product_id=uuid.uuid4(), quantity=1, now=datetime.now(UTC)
    )
    order_id = uuid.uuid4()
    cart.lock_for_checkout(order_id=order_id)
    await repo.save(cart)
    await db_session.flush()

    owner = await repo.get_locked_by_order(order_id)

    assert owner is not None
    assert owner.user_id == user_id


async def test_get_locked_by_order_returns_none_for_unknown_order(
    db_session: AsyncSession,
) -> None:
    repo = CartRepository(db_session)

    owner = await repo.get_locked_by_order(uuid.uuid4())

    assert owner is None


async def test_outbox_inserts_wake_both_publishers_after_commit(
    db_engine: AsyncEngine,
    postgres_container: PostgresContainer,
) -> None:
    dsn = to_asyncpg_dsn(postgres_container.get_connection_url())
    order_id = uuid.uuid4()
    async with db_engine.begin() as connection:
        await connection.run_sync(lambda conn: _run(_WAKEUP_REVISION, conn, "upgrade"))

    try:
        async with (
            OutboxListener(dsn, channel=COMMAND_WAKEUP_CHANNEL) as command_listener,
            OutboxListener(dsn) as event_listener,
        ):
            async with db_engine.begin() as connection:
                await connection.execute(
                    insert(ReservationOutboxModel).values(
                        id=uuid.uuid4(),
                        order_id=order_id,
                        command_type="inventory.reserve.v1",
                        payload={},
                    )
                )
                await connection.execute(
                    insert(OutboxMessage).values(
                        aggregate_type="Order",
                        aggregate_id=order_id,
                        event_type="order.completed.v1",
                        payload={},
                        occurred_at=datetime.now(UTC),
                    )
                )
                # NOTIFY must wait for the transaction, even with the listeners ready.
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(command_listener.wait_for_wakeup(10), 0.1)
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(event_listener.wait_for_wakeup(10), 0.1)

            async with asyncio.timeout(5):
                await asyncio.gather(
                    command_listener.wait_for_wakeup(30),
                    event_listener.wait_for_wakeup(30),
                )
    finally:
        async with db_engine.begin() as connection:
            await connection.execute(
                delete(ReservationOutboxModel).where(
                    ReservationOutboxModel.order_id == order_id
                )
            )
            await connection.execute(
                delete(OutboxMessage).where(OutboxMessage.aggregate_id == order_id)
            )
            await connection.run_sync(
                lambda conn: _run(_WAKEUP_REVISION, conn, "downgrade")
            )
