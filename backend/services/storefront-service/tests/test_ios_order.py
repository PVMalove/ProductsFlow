from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs
from uuid import uuid4

import grpc
import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from google.protobuf.timestamp_pb2 import Timestamp
from jwt.algorithms import RSAAlgorithm
from kernel_platform.grpc_contracts import order_customer_pb2 as wire
from kernel_platform.grpc_contracts import order_customer_pb2_grpc as services
from kernel_platform.grpc_contracts.money_pb2 import Money
from kernel_platform.security.keycloak_access import (
    KeycloakAccessVerifier,
    KeycloakExchange,
)

from core.application.profile import Profile
from hosts.http_api import app
from infrastructure.order_rpc import GrpcOrderGateway


async def test_ios_checkout_can_recover_with_only_an_idempotency_key() -> None:
    now = datetime.now(UTC)
    subject, user, version, order_id, key = (uuid4() for _ in range(5))
    issuer = "https://keycloak.example.test/realms/productsflow"
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    public["kid"] = "ios-order-test-key"

    def token(**overrides: object) -> str:
        return jwt.encode(
            {
                "iss": issuer,
                "sub": str(subject),
                "pf_user_id": str(user),
                "exp": now + timedelta(minutes=2),
                "aud": "productsflow-bff",
                "azp": "productsflow-ios",
                "scope": "bff-access",
            }
            | overrides,
            private,
            algorithm="RS256",
            headers={"kid": "ios-order-test-key"},
        )

    original = token()
    delegated = token(
        aud="order-api",
        azp="productsflow-bff",
        scope="order-access",
        exp=now + timedelta(seconds=30),
    )
    created = Timestamp()
    created.FromDatetime(now)
    money = Money(currency="RUB", amount_minor=1000)
    order = wire.Order(
        order_id=str(order_id),
        status=wire.ORDER_STATUS_PENDING,
        created_at=created,
        total=money,
    )
    checkouts = 0
    is_active = True

    def keycloak(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"keys": [public]})
        body = parse_qs(request.content.decode())
        assert body["subject_token"] == [original]
        assert body["audience"] == ["order-api"]
        assert body["scope"] == ["order-access"]
        return httpx.Response(
            200,
            json={
                "access_token": delegated,
                "token_type": "Bearer",
                "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
            },
        )

    class Profiles:
        async def get_current(self, token: str) -> Profile:
            assert token == original
            return Profile(user, "user", is_active=is_active)

    class Order(services.OrderCustomerServiceServicer):
        async def GetCheckoutQuote(self, request, context):
            assert (
                dict(context.invocation_metadata())["authorization"]
                == "Bearer " + delegated
            )
            assert request.cart_version == str(version)
            return wire.CheckoutQuote(cart_version=str(version), total=money)

        async def Checkout(self, request, context):
            nonlocal checkouts
            assert (
                dict(context.invocation_metadata())["authorization"]
                == "Bearer " + delegated
            )
            assert request.idempotency_key == str(key)
            assert request.payment_method_token == "test-purchase"
            assert request.expected_total == money
            checkouts += 1
            return wire.CheckoutResponse(order=order, replayed=checkouts > 1)

        async def GetCheckoutResult(self, request, context):
            assert (
                dict(context.invocation_metadata())["authorization"]
                == "Bearer " + delegated
            )
            assert request.idempotency_key == str(key)
            return order

    server = grpc.aio.server()
    services.add_OrderCustomerServiceServicer_to_server(Order(), server)
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(keycloak)) as http,
            grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as storefront,
        ):
            jwks = issuer + "/protocol/openid-connect/certs"
            verifier = KeycloakAccessVerifier(
                http,
                issuer=issuer,
                jwks_url=jwks,
                audience="productsflow-bff",
                authorized_party="productsflow-ios",
                scope="bff-access",
            )
            exchange = KeycloakExchange(
                http,
                issuer=issuer,
                jwks_url=jwks,
                client_id="productsflow-bff",
                client_secret="test-secret",
                audience="order-api",
                scope="order-access",
            )
            app.state.orders = GrpcOrderGateway(
                channel, verifier, exchange, Profiles(), 5
            )
            headers = {
                "Authorization": "Bearer " + original,
                "Idempotency-Key": str(key),
            }
            prefix = "/api/ios/v1/orders/"
            quote = await storefront.get(
                prefix + "checkout-quote",
                headers=headers,
                params={"cart_version": str(version)},
            )
            assert quote.status_code == 200
            assert quote.json()["data"]["total"] == {
                "amount_minor": 1000,
                "currency": "RUB",
            }

            bad_body = await storefront.post(
                prefix + "checkout", headers=headers, json={}
            )
            assert bad_body.status_code == 422
            assert bad_body.json()["error"]["code"] == "invalid_body"
            body = {
                "cart_version": str(version),
                "expected_total": quote.json()["data"]["total"],
                "payment_method_token": "test-purchase",
            }
            created_response = await storefront.post(
                prefix + "checkout", headers=headers, json=body
            )
            repeated = await storefront.post(
                prefix + "checkout", headers=headers, json=body
            )
            assert created_response.status_code == repeated.status_code == 201
            assert repeated.headers["location"] == prefix + str(order_id)

            restored = await storefront.get(prefix + "checkout-result", headers=headers)
            assert restored.status_code == 200
            assert restored.headers["cache-control"] == "no-store"
            assert restored.json()["data"]["order_id"] == str(order_id)
            assert "payment_method_token" not in restored.text

            is_active = False
            denied = await storefront.post(
                prefix + "checkout", headers=headers, json=body
            )
            assert denied.status_code == 403
            assert checkouts == 2
    finally:
        del app.state.orders
        await server.stop(grace=0)
