from uuid import UUID, uuid4

import httpx
import pytest
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.container import Container
from infrastructure.db.audit import ProductAuditLog
from infrastructure.db.entity_configurations.models import ProductModel
from infrastructure.db.tenancy import CatalogTenantMembership, is_tenant_member
from tests.integration.fake_identity_gateway import FakeIdentityGateway

pytestmark = pytest.mark.asyncio(loop_scope="session")

_PRODUCTS = "/api/v1/products"
_PAYLOAD = {
    "name": "Drill",
    "description": "Cordless",
    "price": 42.5,
    "category": "Tools",
}


async def test_strict_http_scope_excludes_other_tenants_and_blocks_nonmembers(
    catalog_client: httpx.AsyncClient,
    catalog_container: Container,
    identity_gateway: FakeIdentityGateway,
    db_session: AsyncSession,
) -> None:
    catalog_container.config.catalog_tenant_required.override(True)
    tenant_a, tenant_b = uuid4(), uuid4()
    owner = uuid4()
    identity_gateway.register("member", user_id=owner)
    identity_gateway.register("outsider", user_id=uuid4())
    db_session.add_all(
        [
            CatalogTenantMembership(tenant_id=tenant_a, user_id=owner),
            CatalogTenantMembership(tenant_id=tenant_b, user_id=owner),
        ]
    )
    await db_session.flush()

    missing = await catalog_client.get(_PRODUCTS)
    assert missing.status_code == 400
    duplicate = await catalog_client.get(
        _PRODUCTS,
        headers=[
            ("X-Catalog-Tenant", str(tenant_a)),
            ("x-catalog-tenant", str(tenant_b)),
        ],
    )
    assert duplicate.status_code == 400
    outsider = await catalog_client.get(
        _PRODUCTS,
        headers={"X-Catalog-Tenant": str(tenant_a), "Authorization": "Bearer outsider"},
    )
    assert outsider.status_code == 403

    member_a = {"X-Catalog-Tenant": str(tenant_a), "Authorization": "Bearer member"}
    member_b = {"X-Catalog-Tenant": str(tenant_b), "Authorization": "Bearer member"}
    created = await catalog_client.post(_PRODUCTS, headers=member_a, json=_PAYLOAD)
    assert created.status_code == 201, created.text
    created_id = UUID(created.json()["data"]["id"])
    path = f"{_PRODUCTS}/{created_id}"

    correct = await catalog_client.get(path, headers=member_a)
    assert correct.status_code == 200, correct.text
    other = await catalog_client.get(path, headers=member_b)
    assert other.status_code == 404, other.text
    wrong_update = await catalog_client.patch(
        path, headers=member_b, json={"price": 99}
    )
    assert wrong_update.status_code == 404, wrong_update.text

    scoped_list = await catalog_client.get(
        _PRODUCTS, headers={"X-Catalog-Tenant": str(tenant_a)}
    )
    assert scoped_list.status_code == 200
    assert [p["id"] for p in scoped_list.json()["data"]] == [str(created_id)]
    foreign_list = await catalog_client.get(
        _PRODUCTS, headers={"X-Catalog-Tenant": str(tenant_b)}
    )
    assert foreign_list.status_code == 200
    assert foreign_list.json()["data"] == []

    product = await db_session.get(ProductModel, created_id)
    assert product is not None and product.tenant_id == tenant_a
    audit = await db_session.scalar(
        select(ProductAuditLog).where(ProductAuditLog.product_id == created_id)
    )
    assert audit is not None and audit.tenant_id == tenant_a
    event = await db_session.scalar(
        select(OutboxMessage).where(OutboxMessage.aggregate_id == created_id)
    )
    assert event is not None and event.payload["tenant_id"] == str(tenant_a)

    catalog_container.config.catalog_tenant_required.override(False)
    assert (await catalog_client.get(path)).status_code == 404


async def test_membership_cannot_be_revoked_midway_through_an_authorized_write(
    db_engine: AsyncEngine,
) -> None:
    tenant, actor = uuid4(), uuid4()
    sessions = async_sessionmaker(db_engine)
    revoke = delete(CatalogTenantMembership).where(
        CatalogTenantMembership.tenant_id == tenant,
        CatalogTenantMembership.user_id == actor,
    )
    async with sessions.begin() as session:
        session.add(CatalogTenantMembership(tenant_id=tenant, user_id=actor))
    try:
        async with sessions.begin() as writer:
            assert await is_tenant_member(writer, tenant, actor, for_write=True)
            with pytest.raises(DBAPIError, match="lock timeout"):
                async with sessions.begin() as admin:
                    await admin.execute(text("SET LOCAL lock_timeout = '100ms'"))
                    await admin.execute(revoke)

        async with sessions.begin() as admin:
            await admin.execute(revoke)
        async with sessions.begin() as writer:
            assert not await is_tenant_member(writer, tenant, actor, for_write=True)
    finally:
        async with sessions.begin() as admin:
            await admin.execute(revoke)
