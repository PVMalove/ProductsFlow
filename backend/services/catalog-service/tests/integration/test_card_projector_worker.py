import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from aio_pika import Message
from aio_pika.abc import AbstractChannel
from alembic import command
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.topology import declare_topology
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from hosts.card_projector_migrator import card_migration_config
from hosts.card_projector_worker import (
    QUEUE_NAME,
    ROUTING_KEYS,
    build_card_projector_handler,
)
from infrastructure.read_model.models import CatalogCardRow
from infrastructure.read_model.reader import PostgresCardReader

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_broker_projects_four_streams_with_ordering_and_tenant_isolation(
    channel: AbstractChannel, db_engine: AsyncEngine
) -> None:
    async with db_engine.begin() as connection:
        await connection.run_sync(
            lambda conn: command.upgrade(card_migration_config(conn), "head")
        )
        await connection.run_sync(
            lambda conn: command.upgrade(card_migration_config(conn), "head")
        )
    sessions = async_sessionmaker(db_engine)
    queue = await declare_topology(
        channel, "catalog", queue_name=QUEUE_NAME, routing_keys=ROUTING_KEYS
    )
    consumer = await consume(
        queue, build_card_projector_handler(sessions), prefetch_count=1
    )
    exchange = await channel.get_exchange(EVENTS_EXCHANGE_NAME)
    owner, product, tenant_product, tenant, marker = (uuid4() for _ in range(5))
    now = datetime.now(UTC)

    async def publish(event: str, event_id: int, **payload: object) -> None:
        await exchange.publish(
            Message(json.dumps(payload).encode(), message_id=str(event_id), type=event),
            routing_key=event,
        )

    def snapshot(
        product_id: UUID, revision: int, scope: UUID | None = None
    ) -> dict[str, object]:
        return {
            "product_id": str(product_id),
            "user_id": str(owner),
            "name": "Power drill",
            "category": "Tools",
            "price": 35.25,
            "search_revision": revision,
            "created_at_utc": now.isoformat(),
            "tenant_id": str(scope) if scope is not None else None,
        }

    async def stock(product_id: UUID, version: int, available: int) -> None:
        await publish(
            "inventory.stock_updated.v1",
            version,
            product_id=str(product_id),
            available_stock=available,
            reserved_stock=1,
        )

    async def wait_for_revision(product_id: UUID, revision: int) -> None:
        async with asyncio.timeout(10):
            while True:
                async with sessions() as session:
                    row = await session.get(CatalogCardRow, product_id)
                    if row is not None and row.catalog_search_revision == revision:
                        return
                await asyncio.sleep(0.05)

    try:
        await stock(product, 20, 6)
        await stock(product, 19, 99)
        await stock(tenant_product, 21, 9)
        await publish("inventory.reserved.v1", 22, reservation_id=str(uuid4()))
        for version, amount in ((71, 4), (71, 4), (70, 2)):
            sold_at = now if version == 71 else now - timedelta(days=1)
            await publish(
                "order.completed.v1",
                version,
                completed_at=sold_at.isoformat(),
                items=[
                    {"product_id": str(product), "quantity": amount},
                    {"product_id": str(tenant_product), "quantity": 1},
                ],
            )
        await publish(
            "user.registered.v1", 8, user_id=str(owner), is_active=True, role="user"
        )
        await publish("user.role_changed.v1", 11, user_id=str(owner), role="admin")
        await publish("product.created.v2", 100, **snapshot(product, 3))
        await publish("product.created.v2", 101, **snapshot(tenant_product, 1, tenant))
        await publish("product.updated.v2", 102, **snapshot(product, 2))
        await publish("product.updated.v2", 103, **snapshot(tenant_product, 9, uuid4()))
        await publish(
            "product.image_updated.v2",
            104,
            product_id=str(product),
            s3_key="products/drill.jpg",
            updated_at=now.isoformat(),
        )
        await publish("product.created.v2", 105, **snapshot(marker, 1))
        await wait_for_revision(marker, 1)

        async with sessions() as session:
            reader = PostgresCardReader(session)
            cards = await reader.get_by_ids([product, tenant_product])
            assert set(cards) == {product}
            assert cards[product].image_s3_key == "products/drill.jpg"
            row = await session.get(CatalogCardRow, product)
            assert row is not None
            assert row.catalog_search_revision == 3
            assert (row.available_stock, row.reserved_stock, row.total_sold_count) == (
                6,
                1,
                6,
            )
            assert row.last_sold_at_utc == now
            row = await session.get(CatalogCardRow, tenant_product)
            assert row is not None
            assert row.tenant_id == tenant
            assert row.catalog_search_revision == 1
            assert (row.available_stock, row.reserved_stock, row.total_sold_count) == (
                0,
                0,
                0,
            )

        await publish("user.deactivated.v1", 10, user_id=str(owner))
        await publish("user.activated.v1", 9, user_id=str(owner))
        await publish(
            "product.deleted.v2", 106, product_id=str(product), search_revision=4
        )
        await publish("product.created.v2", 107, **snapshot(product, 3))
        await publish("product.updated.v2", 108, **snapshot(marker, 2))
        await wait_for_revision(marker, 2)
        async with sessions() as session:
            reader = PostgresCardReader(session)
            assert await reader.get_by_ids([product, marker]) == {}
            row = await session.get(CatalogCardRow, product)
            assert row is not None and row.status == "deleted"
    finally:
        await queue.cancel(consumer)
        async with db_engine.begin() as connection:
            await connection.run_sync(
                lambda conn: command.downgrade(card_migration_config(conn), "base")
            )
