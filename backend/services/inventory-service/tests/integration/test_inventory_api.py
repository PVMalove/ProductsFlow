"""Сквозной HTTP через реальный Postgres (issue #367, Seams for TDD #8, по
образцу support's test_support_api.py): 200 для admin, 403 для не-admin,
401 без токена, audit-строка действительно создана."""

import uuid

import httpx
import pytest
from dependency_injector import providers
from persistence_postgres.outbox.models import Base
from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from core.container import Container
from hosts.http_api.main import create_app
from infrastructure.db.audit import InventoryAuditLog
from infrastructure.db.engine import build_engine
from infrastructure.db.entity_configurations.models import InventoryModel
from tests.integration.fake_identity_client import FakeIdentityClient

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _seed_zero_inventory(db_session: AsyncSession, product_id: uuid.UUID) -> None:
    db_session.add(InventoryModel(product_id=product_id, quantity=0))
    await db_session.flush()


async def test_adjust_inventory_stock_requires_authentication(
    inventory_client: httpx.AsyncClient,
) -> None:
    response = await inventory_client.post(
        f"/api/v1/inventory/{uuid.uuid4()}/adjustments",
        json={"delta": 1, "reason": "?"},
    )

    assert response.status_code == 401


async def test_adjust_inventory_stock_rejects_non_admin(
    inventory_client: httpx.AsyncClient,
    identity_client: FakeIdentityClient,
    db_session: AsyncSession,
) -> None:
    product_id = uuid.uuid4()
    await _seed_zero_inventory(db_session, product_id)
    identity_client.register("user-token", user_id=uuid.uuid4(), role="user")

    response = await inventory_client.post(
        f"/api/v1/inventory/{product_id}/adjustments",
        json={"delta": 5, "reason": "приход"},
        headers={"Authorization": "Bearer user-token"},
    )

    assert response.status_code == 403


async def test_adjust_inventory_stock_fails_closed_when_identity_unavailable(
    inventory_client: httpx.AsyncClient,
    identity_client: FakeIdentityClient,
    db_session: AsyncSession,
) -> None:
    product_id = uuid.uuid4()
    await _seed_zero_inventory(db_session, product_id)
    identity_client.register("admin-token", user_id=uuid.uuid4(), role="admin")
    identity_client.unavailable = True

    response = await inventory_client.post(
        f"/api/v1/inventory/{product_id}/adjustments",
        json={"delta": 5, "reason": "приход"},
        headers={"Authorization": "Bearer admin-token"},
    )

    assert response.status_code == 503


async def test_adjust_inventory_stock_succeeds_for_admin_and_writes_audit_row(
    inventory_client: httpx.AsyncClient,
    identity_client: FakeIdentityClient,
    db_session: AsyncSession,
) -> None:
    product_id = uuid.uuid4()
    await _seed_zero_inventory(db_session, product_id)
    identity_client.register("admin-token", user_id=uuid.uuid4(), role="admin")

    response = await inventory_client.post(
        f"/api/v1/inventory/{product_id}/adjustments",
        json={"delta": 5, "reason": "приход"},
        headers={"Authorization": "Bearer admin-token"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["data"]["quantity"] == 5
    assert body["data"]["product_id"] == str(product_id)

    audit_rows = (
        await db_session.scalars(
            select(InventoryAuditLog).where(InventoryAuditLog.product_id == product_id)
        )
    ).all()
    assert len(audit_rows) == 1
    assert audit_rows[0].action == "adjusted"


async def test_adjust_inventory_stock_rejects_negative_result_as_conflict(
    inventory_client: httpx.AsyncClient,
    identity_client: FakeIdentityClient,
    db_session: AsyncSession,
) -> None:
    product_id = uuid.uuid4()
    await _seed_zero_inventory(db_session, product_id)
    identity_client.register("admin-token", user_id=uuid.uuid4(), role="admin")

    response = await inventory_client.post(
        f"/api/v1/inventory/{product_id}/adjustments",
        json={"delta": -1, "reason": "недостача"},
        headers={"Authorization": "Bearer admin-token"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "negative_stock_adjustment"


async def test_adjust_inventory_stock_returns_404_for_unknown_product(
    inventory_client: httpx.AsyncClient,
    identity_client: FakeIdentityClient,
) -> None:
    identity_client.register("admin-token", user_id=uuid.uuid4(), role="admin")

    response = await inventory_client.post(
        f"/api/v1/inventory/{uuid.uuid4()}/adjustments",
        json={"delta": 1, "reason": "?"},
        headers={"Authorization": "Bearer admin-token"},
    )

    assert response.status_code == 404


async def test_v2_stock_representation_and_audited_adjustment(
    inventory_client: httpx.AsyncClient,
    identity_client: FakeIdentityClient,
    db_session: AsyncSession,
) -> None:
    product_id = uuid.uuid4()
    db_session.add(InventoryModel(product_id=product_id, quantity=8, reserved=2))
    await db_session.flush()
    root = f"/api/v2/inventory/{product_id}"
    response = await inventory_client.get(root)
    assert response.json() == {
        "product_id": str(product_id),
        "quantity": 8,
        "reserved": 2,
        "available": 6,
    }
    etag = response.headers["etag"]
    assert (
        await inventory_client.get(
            root, headers={"If-None-Match": f' "known", W/{etag}'}
        )
    ).status_code == 304

    adjustment = {"delta": 4, "reason": "приход"}
    rejected = await inventory_client.post(f"{root}/adjustments", json=adjustment)
    assert rejected.status_code == 401
    assert rejected.headers["content-type"] == "application/problem+json"
    identity_client.register("admin-token", user_id=uuid.uuid4(), role="admin")
    changed = await inventory_client.post(
        f"{root}/adjustments",
        headers={"Authorization": "Bearer admin-token"},
        json=adjustment,
    )
    assert changed.json() == {"product_id": str(product_id), "quantity": 12}
    refreshed = await inventory_client.get(root, headers={"If-None-Match": etag})
    assert refreshed.status_code == 200
    assert refreshed.json()["available"] == 10
    assert refreshed.headers["etag"] != etag
    absent = await inventory_client.get(f"/api/v2/inventory/{uuid.uuid4()}")
    assert absent.status_code == 404
    assert absent.headers["content-type"] == "application/problem+json"


async def test_stock_reads_replica_and_adjustments_use_primary(
    db_engine: AsyncEngine,
    inventory_graph: Container,
    identity_client: FakeIdentityClient,
) -> None:
    product_id = uuid.uuid4()
    async with db_engine.begin() as connection:
        await connection.execute(
            insert(InventoryModel).values(product_id=product_id, quantity=5)
        )
    inventory_graph.sessionmaker.override(
        providers.Object(async_sessionmaker(db_engine, expire_on_commit=False))
    )
    inventory_graph.identity.override(providers.Object(identity_client))
    identity_client.register("admin-token", user_id=uuid.uuid4(), role="admin")

    try:
        with PostgresContainer("postgres:18.0", driver="asyncpg") as postgres:
            replica = build_engine(postgres.get_connection_url())
            try:
                async with replica.begin() as connection:
                    await connection.run_sync(Base.metadata.create_all)
                    await connection.execute(
                        insert(InventoryModel).values(product_id=product_id, quantity=9)
                    )
                inventory_graph.read_engine.override(providers.Object(replica))
                transport = httpx.ASGITransport(app=create_app(inventory_graph))
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://inventory"
                ) as client:
                    root = f"/api/v2/inventory/{product_id}"
                    before = await client.get(root)
                    changed = await client.post(
                        f"{root}/adjustments",
                        headers={"Authorization": "Bearer admin-token"},
                        json={"delta": 2, "reason": "приход"},
                    )
                    after = await client.get(root)
                assert (
                    before.status_code
                    == after.status_code
                    == changed.status_code
                    == 200
                )
                assert before.json()["quantity"] == after.json()["quantity"] == 9
                assert after.headers["etag"] == before.headers["etag"]
                assert changed.json()["quantity"] == 7
                async with db_engine.connect() as connection:
                    quantity = await connection.scalar(
                        select(InventoryModel.quantity).where(
                            InventoryModel.product_id == product_id
                        )
                    )
                    assert quantity == 7
            finally:
                await replica.dispose()
    finally:
        async with db_engine.begin() as connection:
            await connection.execute(
                delete(InventoryModel).where(InventoryModel.product_id == product_id)
            )


async def test_initialize_stock_is_authenticated_and_keeps_an_existing_quantity(
    inventory_client: httpx.AsyncClient,
    identity_client: FakeIdentityClient,
    db_session: AsyncSession,
) -> None:
    product_id = uuid.uuid4()
    path = f"/api/v1/inventory/{product_id}/initialize"
    assert (await inventory_client.post(path)).status_code == 401
    identity_client.register("warehouse-user", user_id=uuid.uuid4())
    headers = {"Authorization": "Bearer warehouse-user"}
    first = await inventory_client.post(path, headers=headers)
    assert first.status_code == 201
    assert first.json()["data"] == {"product_id": str(product_id), "quantity": 0}
    row = await db_session.get(InventoryModel, product_id)
    assert row is not None
    row.quantity = 11
    await db_session.flush()
    repeated = await inventory_client.post(path, headers=headers)
    assert repeated.status_code == 201
    assert repeated.json()["data"]["quantity"] == 11
