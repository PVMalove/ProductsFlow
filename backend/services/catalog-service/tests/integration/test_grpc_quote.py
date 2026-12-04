import uuid
from datetime import UTC, datetime, timedelta

import grpc
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from kernel_platform.grpc_contracts import catalog_quote_pb2 as messages
from kernel_platform.grpc_contracts import catalog_quote_pb2_grpc as services
from kernel_platform.security.keycloak_access import KeycloakAccessVerifier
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


async def test_catalog_quote_accepts_only_the_order_delegated_token(
    db_engine: AsyncEngine,
) -> None:
    issuer = "https://keycloak.example.test/realms/productsflow"
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    key["kid"] = "quote-test-key"
    valid = {
        "iss": issuer,
        "aud": "catalog-checkout",
        "azp": "order-api",
        "scope": "checkout-quote",
        "sub": str(uuid.uuid4()),
        "pf_user_id": str(uuid.uuid4()),
        "exp": datetime.now(UTC) + timedelta(minutes=1),
    }

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"keys": [key]})
        )
    ) as http:
        verifier = KeycloakAccessVerifier(
            http,
            issuer=issuer,
            jwks_url=issuer + "/protocol/openid-connect/certs",
            audience="catalog-checkout",
            authorized_party="order-api",
            scope="checkout-quote",
        )
        server = grpc.aio.server()
        services.add_CatalogQuoteServiceServicer_to_server(
            CatalogQuoteService(
                async_sessionmaker(db_engine),
                QuoteVerifier(),
                delegated_issuer=issuer,
                delegated_verifier=verifier,
            ),
            server,
        )
        port = server.add_insecure_port("127.0.0.1:0")
        await server.start()
        try:
            async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
                stub = services.CatalogQuoteServiceStub(channel)
                for overrides, expected in (
                    ({"aud": "order-api"}, grpc.StatusCode.UNAUTHENTICATED),
                    ({"azp": "productsflow-bff"}, grpc.StatusCode.UNAUTHENTICATED),
                    ({"scope": "order-access"}, grpc.StatusCode.UNAUTHENTICATED),
                    ({}, grpc.StatusCode.NOT_FOUND),
                ):
                    token = jwt.encode(
                        valid | overrides,
                        private_key,
                        algorithm="RS256",
                        headers={"kid": "quote-test-key"},
                    )
                    with pytest.raises(grpc.aio.AioRpcError) as result:
                        await stub.GetCheckoutQuote(
                            messages.GetCheckoutQuoteRequest(
                                product_id=str(uuid.uuid4()),
                                quantity=1,
                            ),
                            metadata=(("authorization", "Bearer " + token),),
                            timeout=5,
                        )
                    assert result.value.code() is expected
        finally:
            await server.stop(grace=0)
