from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs
from uuid import uuid4

import grpc
import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from kernel_platform.grpc_contracts import identity_profile_pb2 as messages
from kernel_platform.grpc_contracts import identity_profile_pb2_grpc as services

from hosts.http_api import app
from infrastructure.profile_rpc import KeycloakProfileGateway


async def test_ios_profile_exchanges_only_the_verified_subject() -> None:
    issuer = "https://keycloak.example.test/realms/productsflow"
    user_id = uuid4()
    subject = str(uuid4())
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    key["kid"] = "test-key"
    now = datetime.now(UTC)

    def token(**claims: object) -> str:
        return jwt.encode(
            {"iss": issuer, "sub": subject, "pf_user_id": str(user_id)} | claims,
            private_key,
            algorithm="RS256",
            headers={"kid": "test-key"},
        )

    ios = token(
        aud="productsflow-bff", azp="productsflow-ios", exp=now + timedelta(minutes=5)
    )
    delegated_claims = {
        "azp": "productsflow-bff",
        "aud": "identity-profile",
        "scope": "identity-profile",
        "exp": now + timedelta(minutes=1),
    }
    delegated = token(**delegated_claims)
    exchange_count = 0
    profile_count = 0

    def keycloak(request: httpx.Request) -> httpx.Response:
        nonlocal exchange_count
        if request.method == "GET":
            return httpx.Response(200, json={"keys": [key]})
        exchange_count += 1
        assert request.url == issuer + "/protocol/openid-connect/token"
        assert request.headers["authorization"].startswith("Basic ")
        form = parse_qs(request.content.decode())
        assert form["subject_token"] == [ios]
        assert form["audience"] == form["scope"] == ["identity-profile"]
        assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:token-exchange"]
        return httpx.Response(
            200,
            json={
                "access_token": delegated,
                "token_type": "Bearer",
                "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
            },
        )

    class Identity:
        async def GetCurrentUserProfile(self, request, context):
            nonlocal profile_count
            profile_count += 1
            assert dict(context.invocation_metadata())["authorization"] == (
                "Bearer " + delegated
            )
            return messages.UserProfile(
                user_id=str(user_id), role="user", is_active=True
            )

    server = grpc.aio.server()
    services.add_IdentityProfileServiceServicer_to_server(Identity(), server)
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with (
            grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel,
            httpx.AsyncClient(transport=httpx.MockTransport(keycloak)) as http,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as storefront,
        ):
            app.state.profile = KeycloakProfileGateway(
                http,
                channel,
                issuer=issuer,
                jwks_url=issuer + "/protocol/openid-connect/certs",
                client_secret="test-client-secret",
                timeout=5,
            )
            missing = await storefront.get("/api/ios/v1/me")
            unrelated = token(
                aud="productsflow-bff",
                azp="productsflow-web",
                exp=now + timedelta(minutes=5),
            )
            wrong_client = await storefront.get(
                "/api/ios/v1/me", headers={"Authorization": "Bearer " + unrelated}
            )
            assert missing.status_code == wrong_client.status_code == 401
            assert exchange_count == profile_count == 0
            authorization = {"Authorization": "Bearer " + ios}
            result = await storefront.get("/api/ios/v1/me", headers=authorization)
            assert result.status_code == 200
            assert result.headers["cache-control"] == "no-store"
            assert result.json()["data"] == {
                "user_id": str(user_id),
                "role": "user",
                "is_active": True,
            }

            delegated = token(**delegated_claims, sub=str(uuid4()))
            changed_subject = await storefront.get(
                "/api/ios/v1/me", headers=authorization
            )
            assert changed_subject.status_code == 503
            assert exchange_count == 2
            assert profile_count == 1
    finally:
        del app.state.profile
        await server.stop(grace=0)
