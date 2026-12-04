import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import grpc
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from kernel_platform.grpc_contracts import catalog_quote_pb2 as catalog_wire
from kernel_platform.grpc_contracts import catalog_quote_pb2_grpc as catalog_services
from kernel_platform.grpc_contracts import order_customer_pb2 as wire
from kernel_platform.grpc_contracts import order_customer_pb2_grpc as services
from kernel_platform.grpc_contracts.money_pb2 import Money
from kernel_platform.security.keycloak_access import (
    KeycloakAccessVerifier,
    KeycloakExchange,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hosts.grpc_customer import OrderCustomerService
from infrastructure.rpc.catalog_client import GrpcCatalogClient
from infrastructure.rpc.delegating_catalog import DelegatingCatalogClient

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_customer_grpc_delegates_quotes_and_recovers_confirmed_orders(
    saga_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    buyer_id, other_id, subject = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    product_id = uuid.uuid4()
    issuer = "https://keycloak.example.test/realms/productsflow"
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    public["kid"] = "test-key"
    now = datetime.now(UTC)

    def token(**claims: object) -> str:
        return jwt.encode(
            {
                "iss": issuer,
                "sub": str(subject),
                "exp": now + timedelta(seconds=60),
                "aud": "order-api",
                "azp": "productsflow-bff",
                "scope": "order-access",
                "pf_user_id": str(buyer_id),
            }
            | claims,
            private,
            algorithm="RS256",
            headers={"kid": public["kid"]},
        )

    buyer = token()
    delegated = token(
        exp=now + timedelta(seconds=30),
        aud="catalog-checkout",
        azp="order-api",
        scope="checkout-quote",
    )
    quote_count = 0

    def keycloak(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"keys": [public]})
        form = parse_qs(request.content.decode())
        assert form["subject_token"] == [buyer]
        assert form["audience"] == ["catalog-checkout"]
        assert form["scope"] == ["checkout-quote"]
        return httpx.Response(
            200,
            json={
                "access_token": delegated,
                "token_type": "Bearer",
                "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
            },
        )

    class Catalog:
        async def GetCheckoutQuotesBatch(self, request, context):
            nonlocal quote_count
            quote_count += 1
            assert dict(context.invocation_metadata())["authorization"] == (
                "Bearer " + delegated
            )
            assert request.items[0].product_id == str(product_id)
            return catalog_wire.GetCheckoutQuotesBatchReply(
                quotes=[
                    catalog_wire.GetCheckoutQuoteReply(
                        product_id=item.product_id,
                        quantity=item.quantity,
                        unit_price_kopecks=1000,
                    )
                    for item in request.items
                ]
            )

        async def GetCheckoutQuote(self, _request, context):
            await context.abort(grpc.StatusCode.UNIMPLEMENTED, "use batch")

    catalog_server = grpc.aio.server()
    catalog_services.add_CatalogQuoteServiceServicer_to_server(
        Catalog(), catalog_server
    )
    catalog_port = catalog_server.add_insecure_port("127.0.0.1:0")
    await catalog_server.start()
    try:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(keycloak)) as http,
            grpc.aio.insecure_channel(f"127.0.0.1:{catalog_port}") as catalog_channel,
        ):
            jwks = issuer + "/protocol/openid-connect/certs"
            verifier = KeycloakAccessVerifier(
                http,
                issuer=issuer,
                jwks_url=jwks,
                audience="order-api",
                authorized_party="productsflow-bff",
                scope="order-access",
            )
            exchange = KeycloakExchange(
                http,
                issuer=issuer,
                jwks_url=jwks,
                client_id="order-api",
                client_secret="test",
                audience="catalog-checkout",
                scope="checkout-quote",
            )
            server = grpc.aio.server()
            services.add_OrderCustomerServiceServicer_to_server(
                OrderCustomerService(
                    saga_session_factory,
                    verifier,
                    DelegatingCatalogClient(
                        GrpcCatalogClient(catalog_channel, 5), verifier, exchange
                    ),
                    simulate_payment=True,
                ),
                server,
            )
            port = server.add_insecure_port("127.0.0.1:0")
            await server.start()
            try:
                async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
                    stub = services.OrderCustomerServiceStub(channel)
                    metadata = (("authorization", "Bearer " + buyer),)
                    wrong_audience = (("authorization", "Bearer " + delegated),)
                    other = (
                        ("authorization", "Bearer " + token(pf_user_id=str(other_id))),
                    )

                    with pytest.raises(grpc.aio.AioRpcError) as unauthenticated:
                        await stub.GetCart(
                            wire.GetCartRequest(), metadata=wrong_audience, timeout=5
                        )
                    assert (
                        unauthenticated.value.code() is grpc.StatusCode.UNAUTHENTICATED
                    )

                    empty = await stub.GetCart(
                        wire.GetCartRequest(), metadata=metadata, timeout=5
                    )
                    assert not empty.HasField("cart_version")
                    cart = await stub.AddCartLine(
                        wire.AddCartLineRequest(product_id=str(product_id), quantity=1),
                        metadata=metadata,
                        timeout=5,
                    )
                    line_id = cart.lines[0].line_id
                    with pytest.raises(grpc.aio.AioRpcError) as denied:
                        await stub.RemoveCartLine(
                            wire.RemoveCartLineRequest(line_id=line_id),
                            metadata=other,
                            timeout=5,
                        )
                    assert denied.value.code() is grpc.StatusCode.PERMISSION_DENIED

                    changed = await stub.UpdateCartLineQuantity(
                        wire.UpdateCartLineQuantityRequest(line_id=line_id, quantity=2),
                        metadata=metadata,
                        timeout=5,
                    )
                    assert changed.cart_version != cart.cart_version
                    quote = await stub.GetCheckoutQuote(
                        wire.GetCheckoutQuoteRequest(cart_version=changed.cart_version),
                        metadata=metadata,
                        timeout=5,
                    )
                    assert quote.total.amount_minor == 2000

                    key = str(uuid.uuid4())
                    request = wire.CheckoutRequest(
                        cart_version=changed.cart_version,
                        idempotency_key=key,
                        expected_total=Money(amount_minor=2000, currency="RUB"),
                        payment_method_token="success",
                    )
                    first = await stub.Checkout(request, metadata=metadata, timeout=5)
                    assert (
                        first.order.status == wire.ORDER_STATUS_PENDING
                        and not first.replayed
                    )
                    replay = await stub.Checkout(request, metadata=metadata, timeout=5)
                    assert (
                        replay.replayed
                        and replay.order.order_id == first.order.order_id
                    )
                    assert quote_count == 2

                    with pytest.raises(grpc.aio.AioRpcError) as foreign:
                        await stub.GetCheckoutResult(
                            wire.GetCheckoutResultRequest(idempotency_key=key),
                            metadata=other,
                            timeout=5,
                        )
                    assert foreign.value.code() is grpc.StatusCode.NOT_FOUND
                    recovered = await stub.GetCheckoutResult(
                        wire.GetCheckoutResultRequest(idempotency_key=key),
                        metadata=metadata,
                        timeout=5,
                    )
                    assert recovered == first.order
                    cancelled = await stub.CancelOrder(
                        wire.CancelOrderRequest(order_id=recovered.order_id),
                        metadata=metadata,
                        timeout=5,
                    )
                    assert cancelled.status == wire.ORDER_STATUS_CANCELLED
                    observed = await stub.GetOrder(
                        wire.GetOrderRequest(order_id=recovered.order_id),
                        metadata=metadata,
                        timeout=5,
                    )
                    assert observed == cancelled
            finally:
                await server.stop(grace=0)
    finally:
        await catalog_server.stop(grace=0)
