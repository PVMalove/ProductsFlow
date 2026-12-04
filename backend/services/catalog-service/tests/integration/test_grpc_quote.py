import uuid

import grpc
import pytest
from kernel_platform.grpc_contracts import catalog_quote_pb2 as messages
from kernel_platform.grpc_contracts import catalog_quote_pb2_grpc as services
from sqlalchemy import delete, insert, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from hosts.grpc_api import CatalogQuoteService
from infrastructure.db.entity_configurations.models import ProductModel
from infrastructure.db.owner_read_model import OwnerReadModelRow

pytestmark = pytest.mark.asyncio(loop_scope="session")


class QuoteVerifier:
    async def verify_token(self, token: str) -> dict[str, object]:
        if token != "known-token":
            raise ValueError("Invalid token")
        return {"sub": str(uuid.uuid4())}


async def test_grpc_batch_quotes_use_catalog_data_and_owner_visibility(
    db_engine: AsyncEngine,
) -> None:
    sessions = async_sessionmaker(db_engine)
    owner, first, second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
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
                    "id": product_id,
                    "name": name,
                    "category": "Test",
                    "description": name,
                    "price": price,
                    "user_id": owner,
                }
                for product_id, name, price in (
                    (first, "First", 19.99),
                    (second, "Second", 8.05),
                )
            ],
        )
    server = grpc.aio.server()
    services.add_CatalogQuoteServiceServicer_to_server(
        CatalogQuoteService(sessions, QuoteVerifier()), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    meta = (("authorization", "Bearer known-token"),)
    second_item = messages.GetCheckoutQuoteRequest(product_id=str(second), quantity=3)
    first_item = messages.GetCheckoutQuoteRequest(product_id=str(first), quantity=2)
    batch = messages.GetCheckoutQuotesBatchRequest(items=[second_item, first_item])

    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            client = services.CatalogQuoteServiceStub(channel)
            response = await client.GetCheckoutQuotesBatch(
                batch, metadata=meta, timeout=5
            )
            assert [
                (quote.product_id, quote.quantity, quote.unit_price_kopecks)
                for quote in response.quotes
            ] == [(str(second), 3, 805), (str(first), 2, 1999)]
            quote = await client.GetCheckoutQuote(first_item, metadata=meta, timeout=5)
            assert quote.description == "First"
            with pytest.raises(grpc.aio.AioRpcError) as unauthenticated:
                await client.GetCheckoutQuote(first_item, timeout=5)
            assert unauthenticated.value.code() == grpc.StatusCode.UNAUTHENTICATED

            repeated = messages.GetCheckoutQuotesBatchRequest(
                items=[first_item, first_item]
            )
            with pytest.raises(grpc.aio.AioRpcError) as invalid:
                await client.GetCheckoutQuotesBatch(repeated, metadata=meta, timeout=5)
            assert invalid.value.code() == grpc.StatusCode.INVALID_ARGUMENT

            async with sessions.begin() as session:
                await session.execute(
                    update(OwnerReadModelRow)
                    .where(OwnerReadModelRow.user_id == owner)
                    .values(is_active=False)
                )
            with pytest.raises(grpc.aio.AioRpcError) as hidden:
                await client.GetCheckoutQuotesBatch(batch, metadata=meta, timeout=5)
            assert hidden.value.code() == grpc.StatusCode.NOT_FOUND
    finally:
        await server.stop(grace=0)
        async with sessions.begin() as session:
            await session.execute(
                delete(ProductModel).where(ProductModel.id.in_((first, second)))
            )
            await session.execute(
                delete(OwnerReadModelRow).where(OwnerReadModelRow.user_id == owner)
            )
