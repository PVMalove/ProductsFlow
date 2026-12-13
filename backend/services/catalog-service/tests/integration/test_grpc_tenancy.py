from uuid import UUID, uuid4

import grpc
import pytest
from contracts_grpc import catalog_quote_pb2 as quote_pb
from contracts_grpc import catalog_quote_pb2_grpc as quote_grpc
from contracts_grpc import catalog_read_pb2 as read_pb
from contracts_grpc import catalog_read_pb2_grpc as read_grpc
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from hosts.grpc_api import CatalogQuoteService
from hosts.grpc_read import CatalogReadService
from infrastructure.db.entity_configurations.models import ProductModel
from infrastructure.db.owner_read_model import OwnerReadModelRow
from infrastructure.db.tenancy import CatalogTenantMembership
from tests.integration.conftest import FakeImageStorage
from tests.integration.test_product_search_api import FakeProductSearch

pytestmark = pytest.mark.asyncio(loop_scope="session")


class _Verifier:
    def __init__(self, actor: UUID) -> None:
        self._actor = actor

    async def verify_token(self, token: str) -> dict[str, object]:
        assert token == "known-token"
        return {"sub": str(self._actor)}


async def test_grpc_cards_and_quotes_respect_the_same_tenant(
    db_engine: AsyncEngine,
) -> None:
    sessions = async_sessionmaker(db_engine)
    actor, tenant, other_tenant, product_id = (uuid4() for _ in range(4))
    async with sessions.begin() as session:
        session.add_all(
            [
                OwnerReadModelRow(
                    user_id=actor, role="user", is_active=True, last_applied_outbox_id=1
                ),
                CatalogTenantMembership(tenant_id=tenant, user_id=actor),
                ProductModel(
                    id=product_id,
                    tenant_id=tenant,
                    name="Drill",
                    description="Cordless",
                    category="Tools",
                    price=42.5,
                    user_id=actor,
                ),
            ]
        )
    server = grpc.aio.server()
    quote_grpc.add_CatalogQuoteServiceServicer_to_server(
        CatalogQuoteService(sessions, _Verifier(actor), tenant_required=True), server
    )
    read_grpc.add_CatalogReadServiceServicer_to_server(
        CatalogReadService(
            sessions,
            FakeImageStorage(),
            "images",
            FakeProductSearch(),
            "test-service",
            tenant_required=True,
        ),
        server,
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            quotes = quote_grpc.CatalogQuoteServiceStub(channel)
            cards = read_grpc.CatalogReadServiceStub(channel)
            quote = quote_pb.GetCheckoutQuoteRequest(
                product_id=str(product_id), quantity=1
            )
            card = read_pb.GetProductCardRequest(product_id=str(product_id))
            quote_auth = (("authorization", "Bearer known-token"),)
            read_auth = (("authorization", "Bearer test-service"),)
            tenant_header = ("x-catalog-tenant", str(tenant))
            other_header = ("x-catalog-tenant", str(other_tenant))

            with pytest.raises(grpc.aio.AioRpcError) as missing:
                await quotes.GetCheckoutQuote(quote, metadata=quote_auth, timeout=5)
            assert missing.value.code() == grpc.StatusCode.INVALID_ARGUMENT
            with pytest.raises(grpc.aio.AioRpcError) as outside_membership:
                await quotes.GetCheckoutQuote(
                    quote, metadata=(*quote_auth, other_header), timeout=5
                )
            assert outside_membership.value.code() == grpc.StatusCode.PERMISSION_DENIED
            result = await quotes.GetCheckoutQuote(
                quote, metadata=(*quote_auth, tenant_header), timeout=5
            )
            assert result.product_id == str(product_id)

            with pytest.raises(grpc.aio.AioRpcError) as hidden:
                await cards.GetProductCard(
                    card, metadata=(*read_auth, other_header), timeout=5
                )
            assert hidden.value.code() == grpc.StatusCode.NOT_FOUND
            result_card = await cards.GetProductCard(
                card, metadata=(*read_auth, tenant_header), timeout=5
            )
            assert result_card.item.product.product_id == str(product_id)
    finally:
        await server.stop(grace=0)
        async with sessions.begin() as session:
            await session.execute(
                delete(ProductModel).where(ProductModel.id == product_id)
            )
            await session.execute(
                delete(CatalogTenantMembership).where(
                    CatalogTenantMembership.tenant_id == tenant
                )
            )
            await session.execute(
                delete(OwnerReadModelRow).where(OwnerReadModelRow.user_id == actor)
            )
