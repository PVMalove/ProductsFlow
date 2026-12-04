import uuid
from datetime import UTC, datetime

import grpc
import pytest
from kernel_platform.grpc_contracts import catalog_read_pb2 as messages
from kernel_platform.grpc_contracts import catalog_read_pb2_grpc as services
from sqlalchemy import delete, insert, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from hosts.grpc_read import CatalogReadService
from infrastructure.db.entity_configurations.models import ProductModel
from infrastructure.db.owner_read_model import OwnerReadModelRow
from infrastructure.db.product_sales import ProductSalesRow
from infrastructure.db.product_stock import ProductStockRow
from tests.integration.conftest import FakeImageStorage
from tests.integration.test_product_search_api import FakeProductSearch

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_storefront_cards_use_service_auth_current_visibility_and_stock(
    db_engine: AsyncEngine,
) -> None:
    sessions = async_sessionmaker(db_engine)
    owner, cheap, popular = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    category = str(uuid.uuid4())
    async with sessions.begin() as session:
        await session.execute(
            insert(OwnerReadModelRow).values(
                user_id=owner, role="user", is_active=True, last_applied_outbox_id=1
            )
        )
        await session.execute(
            insert(ProductModel),
            [
                {
                    "id": pid,
                    "name": name,
                    "category": category,
                    "description": name,
                    "price": price,
                    "user_id": owner,
                }
                for pid, name, price in (
                    (cheap, "Cheap", 0.5),
                    (popular, "Popular", 3.25),
                )
            ],
        )
        await session.execute(
            insert(ProductStockRow).values(
                product_id=popular,
                available_stock=2,
                reserved_stock=0,
                last_outbox_id=1,
            )
        )
        await session.execute(
            insert(ProductSalesRow).values(
                product_id=popular, total_sold=3, last_sold_at=datetime.now(UTC)
            )
        )

    server = grpc.aio.server()
    services.add_CatalogReadServiceServicer_to_server(
        CatalogReadService(
            sessions, FakeImageStorage(), "images", FakeProductSearch(), "test-service"
        ),
        server,
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    metadata = (("authorization", "Bearer test-service"),)
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = services.CatalogReadServiceStub(channel)
            request = messages.ListProductCardsRequest(
                category=category, limit=1, sort=messages.CATALOG_SORT_POPULAR
            )
            with pytest.raises(grpc.aio.AioRpcError) as unauthorized:
                await stub.ListProductCards(request, timeout=5)
            assert unauthorized.value.code() is grpc.StatusCode.UNAUTHENTICATED

            first = await stub.ListProductCards(request, timeout=5, metadata=metadata)
            assert first.items[0].product.product_id == str(popular)
            assert first.items[0].product.price.amount_minor == 325
            assert first.items[0].in_stock

            request.after = first.next_cursor
            second = await stub.ListProductCards(request, timeout=5, metadata=metadata)
            assert second.items[0].product.product_id == str(cheap)
            assert not second.HasField("next_cursor")

            request.ClearField("after")
            request.only_in_stock = True
            available = await stub.ListProductCards(
                request, timeout=5, metadata=metadata
            )
            assert len(available.items) == 1
            assert available.items[0].product.product_id == str(popular)
            assert not available.HasField("next_cursor")

            async with sessions.begin() as session:
                await session.execute(
                    update(OwnerReadModelRow)
                    .where(OwnerReadModelRow.user_id == owner)
                    .values(is_active=False)
                )
            with pytest.raises(grpc.aio.AioRpcError) as hidden:
                await stub.GetProductCard(
                    messages.GetProductCardRequest(product_id=str(popular)),
                    timeout=5,
                    metadata=metadata,
                )
            assert hidden.value.code() is grpc.StatusCode.NOT_FOUND
            batch = await stub.BatchGetCartProducts(
                messages.BatchGetCartProductsRequest(
                    product_ids=[str(cheap), str(popular)]
                ),
                timeout=5,
                metadata=metadata,
            )
            assert not batch.items
    finally:
        await server.stop(grace=0)
        async with sessions.begin() as session:
            await session.execute(
                delete(ProductSalesRow).where(ProductSalesRow.product_id == popular)
            )
            await session.execute(
                delete(ProductStockRow).where(ProductStockRow.product_id == popular)
            )
            await session.execute(
                delete(ProductModel).where(ProductModel.id.in_((cheap, popular)))
            )
            await session.execute(
                delete(OwnerReadModelRow).where(OwnerReadModelRow.user_id == owner)
            )
