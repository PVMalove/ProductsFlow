from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import grpc
import pytest
from contracts_grpc import catalog_read_pb2 as messages
from contracts_grpc import catalog_read_pb2_grpc as services
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from hosts.grpc_read import CatalogReadService
from infrastructure.read_model.models import (
    CardProjectionBase,
    CatalogCardOwnerRow,
    CatalogCardRow,
)
from tests.integration.conftest import FakeImageStorage
from tests.integration.test_product_search_api import FakeProductSearch

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_grpc_cards_read_the_dedicated_database_without_the_write_pool(
    db_engine: AsyncEngine,
) -> None:
    async with db_engine.begin() as connection:
        await connection.run_sync(CardProjectionBase.metadata.create_all)

    card_sessions = async_sessionmaker(db_engine)
    write_engine = create_async_engine("postgresql+asyncpg://127.0.0.1:1/unavailable")
    tenant, other_tenant, owner = uuid4(), uuid4(), uuid4()
    first, second, hidden = uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    async with card_sessions.begin() as session:
        session.add(
            CatalogCardOwnerRow(
                identity_id=owner,
                identity_role="user",
                identity_is_active=True,
                role_version=1,
                activity_version=1,
            )
        )
        for product_id, scope, created_at in (
            (first, tenant, now),
            (second, tenant, now - timedelta(minutes=1)),
            (hidden, other_tenant, now),
        ):
            session.add(
                CatalogCardRow(
                    product_id=product_id,
                    tenant_id=scope,
                    name="Drill",
                    description="Cordless",
                    price=Decimal("35.25"),
                    category="Tools",
                    status="active",
                    created_at_utc=created_at,
                    owner_id=owner,
                    owner_role="user",
                    owner_is_active=False,
                    available_stock=2,
                    image_s3_key="catalog/drill.jpg",
                )
            )

    server = grpc.aio.server()
    services.add_CatalogReadServiceServicer_to_server(
        CatalogReadService(
            async_sessionmaker(write_engine),
            FakeImageStorage(),
            "images",
            FakeProductSearch(),
            "service-test-token",
            tenant_required=True,
            card_sessions=card_sessions,
        ),
        server,
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    metadata = (
        ("authorization", "Bearer service-test-token"),
        ("x-catalog-tenant", str(tenant)),
    )
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            client = services.CatalogReadServiceStub(channel)
            request = messages.ListProductCardsRequest(category="Tools", limit=1)
            page = await client.ListProductCards(request, metadata=metadata, timeout=5)
            assert [item.product.product_id for item in page.items] == [str(first)]
            assert page.items[0].product.price.amount_minor == 3525
            assert page.items[0].in_stock
            assert "/images/catalog/drill.jpg?" in page.items[0].product.image_url

            request.after = page.next_cursor
            page = await client.ListProductCards(request, metadata=metadata, timeout=5)
            assert [item.product.product_id for item in page.items] == [str(second)]
            assert not page.HasField("next_cursor")

            cards = await client.BatchGetCartProducts(
                messages.BatchGetCartProductsRequest(
                    product_ids=[str(second), str(hidden), str(first)]
                ),
                metadata=metadata,
                timeout=5,
            )
            assert [item.product_id for item in cards.items] == [
                str(second),
                str(first),
            ]
    finally:
        await server.stop(grace=0)
        await write_engine.dispose()
        async with db_engine.begin() as connection:
            await connection.run_sync(CardProjectionBase.metadata.drop_all)
