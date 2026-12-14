import json
from unittest.mock import Mock
from uuid import uuid4

import grpc
import pytest
from aio_pika.abc import AbstractIncomingMessage
from contracts_grpc import catalog_read_pb2 as messages
from contracts_grpc import catalog_read_pb2_grpc as services
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from hosts.card_projector_migrator import main as migrate_cards
from hosts.card_projector_worker import build_card_projector_handler
from hosts.grpc_read import CatalogReadService
from infrastructure.read_model.cache import CardCache
from infrastructure.read_model.cache_options import CardCacheOptions
from infrastructure.read_model.models import CatalogCardOwnerRow, CatalogCardRow
from infrastructure.read_model.routing import (
    CatalogFallbackCapacityExceeded,
    card_shard_router,
)
from infrastructure.read_model.routing_options import CardShardEndpoint, CardSharding
from infrastructure.settings import Settings
from tests.integration.conftest import FakeImageStorage
from tests.integration.test_product_search_api import FakeProductSearch

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _dsn(engine: AsyncEngine, database: str) -> SecretStr:
    return SecretStr(
        engine.url.set(database=database).render_as_string(hide_password=False)
    )


async def _make_databases(engine: AsyncEngine, *databases: str) -> None:
    async with engine.connect() as connection:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        for name in databases:
            await connection.execute(text(f"CREATE DATABASE {name}"))


def _event(
    event_type: str, event_id: int, **payload: object
) -> AbstractIncomingMessage:
    return Mock(
        spec=AbstractIncomingMessage,
        type=event_type,
        message_id=str(event_id),
        body=json.dumps(payload).encode(),
    )


async def test_migrator_projects_and_reads_independent_tenant_shards(
    db_engine: AsyncEngine,
    redis_client: Redis,
) -> None:
    await _make_databases(db_engine, "catalog_shard_legacy", "catalog_shard_tenant")
    tenant, unknown, owner, legacy_product, assigned_product = (
        uuid4() for _ in range(5)
    )
    registry = CardSharding(
        registry_version=3,
        shards={
            "legacy": CardShardEndpoint(
                primary_url=_dsn(db_engine, "catalog_shard_legacy")
            ),
            "tenant": CardShardEndpoint(
                primary_url=_dsn(db_engine, "catalog_shard_tenant")
            ),
        },
        tenant_assignments={tenant: "tenant"},
    )
    options = Settings(catalog_read_model_sharding=registry)
    await migrate_cards(options)

    async with card_shard_router(options) as router:
        handle = build_card_projector_handler(router)
        await handle(
            _event("user.registered.v1", 10, user_id=str(owner), is_active=True)
        )
        for product, scope in ((legacy_product, None), (assigned_product, tenant)):
            await handle(
                _event(
                    "product.created.v2",
                    1,
                    product_id=str(product),
                    tenant_id=str(scope) if scope else None,
                    user_id=str(owner),
                    name="Drill",
                    category="Tools",
                    price=3.25,
                    search_revision=1,
                )
            )
        await handle(
            _event(
                "product.image_updated.v2",
                2,
                product_id=str(assigned_product),
                tenant_id=str(tenant),
                s3_key="tools/drill",
            )
        )
        await handle(
            _event(
                "inventory.stock_updated.v1",
                5,
                product_id=str(legacy_product),
                available_stock=3,
            )
        )
        async with router.primary_for(None)() as session:
            assert await session.get(CatalogCardRow, assigned_product) is None
        async with router.primary_for(tenant)() as session:
            assert await session.get(CatalogCardRow, legacy_product) is None
            assert await session.get(CatalogCardOwnerRow, owner) is not None

        cache = CardCache(redis_client, CardCacheOptions(), registry.registry_version)
        server = grpc.aio.server()
        services.add_CatalogReadServiceServicer_to_server(
            CatalogReadService(
                async_sessionmaker(db_engine),
                FakeImageStorage(),
                "test",
                FakeProductSearch(),
                "service-test-token",
                card_router=router,
                card_cache=cache,
            ),
            server,
        )
        port = server.add_insecure_port("127.0.0.1:0")
        await server.start()
        auth = (("authorization", "Bearer service-test-token"),)
        try:
            async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
                read = services.CatalogReadServiceStub(channel)
                request = messages.ListProductCardsRequest(limit=5)
                legacy = await read.ListProductCards(request, metadata=auth)
                assert [card.product.product_id for card in legacy.items] == [
                    str(legacy_product)
                ]
                assert legacy.items[0].in_stock
                assigned_metadata = (*auth, ("x-catalog-tenant", str(tenant)))
                assigned = await read.ListProductCards(
                    request, metadata=assigned_metadata
                )
                assert [card.product.product_id for card in assigned.items] == [
                    str(assigned_product)
                ]
                assert "/tools/drill?" in assigned.items[0].product.image_url
                with pytest.raises(grpc.aio.AioRpcError) as unassigned:
                    await read.ListProductCards(
                        request, metadata=(*auth, ("x-catalog-tenant", str(unknown)))
                    )
                assert unassigned.value.code() == grpc.StatusCode.INVALID_ARGUMENT
                assert unassigned.value.details() == "catalog_tenant_shard_unassigned"

                await handle(_event("user.deactivated.v1", 11, user_id=str(owner)))
                latest = await read.BatchGetCartProducts(
                    messages.BatchGetCartProductsRequest(
                        product_ids=[str(assigned_product)]
                    ),
                    metadata=assigned_metadata,
                )
                assert not latest.items
                cached = await read.ListProductCards(
                    request, metadata=assigned_metadata
                )
                assert [card.product.product_id for card in cached.items] == [
                    str(assigned_product)
                ]
                for key in await redis_client.keys("catalog:readmodel:python:list:*"):
                    await redis_client.pexpire(key, 0)
                closed = await read.ListProductCards(
                    request, metadata=assigned_metadata
                )
                assert not closed.items
        finally:
            await server.stop(0)
            await cache.close()


async def test_fresh_replica_uses_read_only_pool_and_failed_replica_bounds_fallback(
    db_engine: AsyncEngine,
) -> None:
    await _make_databases(db_engine, "catalog_route_primary", "catalog_route_replica")
    primary = _dsn(db_engine, "catalog_route_primary").get_secret_value()
    replica = _dsn(db_engine, "catalog_route_replica")
    options = Settings(
        catalog_read_model_database_url=primary,
        catalog_read_model_replica_url=replica,
        catalog_read_model_max_primary_fallback_concurrency=1,
        catalog_read_model_primary_fallback_wait_timeout_ms=10,
    )
    async with card_shard_router(options, read_replicas=True) as router:
        async with router.read(None) as session:
            assert (
                await session.scalar(text("SELECT current_database()"))
                == "catalog_route_replica"
            )
            assert await session.scalar(text("SHOW transaction_read_only")) == "on"

    options.catalog_read_model_replica_url = SecretStr(
        "postgresql+asyncpg://127.0.0.1:1/catalog_route_replica"
    )
    async with card_shard_router(options, read_replicas=True) as router:
        async with router.read(None) as first:
            assert (
                await first.scalar(text("SELECT current_database()"))
                == "catalog_route_primary"
            )
            with pytest.raises(CatalogFallbackCapacityExceeded):
                async with router.read(None):
                    pytest.fail("Fallback read bypassed its quota")
        async with router.read(None) as recovered_slot:
            assert await recovered_slot.scalar(text("SELECT 1")) == 1
