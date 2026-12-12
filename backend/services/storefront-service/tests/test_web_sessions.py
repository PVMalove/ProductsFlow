import asyncio
import base64
import hashlib
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from contracts.catalog import Money
from contracts.order import Order
from core.application.order import CheckoutConfirmation
from hosts.http_api import app
from infrastructure.web_sessions import EncryptedSessions, WebSessions


async def test_web_login_uses_pkce_and_checkout_requires_live_csrf_session() -> None:
    origin = "https://storefront.test"
    issuer = "https://keycloak.test/realms/productsflow"
    now = datetime.now(UTC)
    user_id, subject, order_id = uuid4(), uuid4(), uuid4()
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    public["kid"] = "web-test-key"
    challenge = nonce = ""
    refreshes = exchanges = logouts = accepted = 0

    def token(**claims: object) -> str:
        return jwt.encode(
            {"iss": issuer, "sub": str(subject), "pf_user_id": str(user_id)} | claims,
            private,
            algorithm="RS256",
            headers={"kid": "web-test-key"},
        )

    def access(expires_in: int) -> str:
        return token(
            azp="productsflow-web",
            aud="productsflow-bff",
            scope="bff-access",
            exp=now + timedelta(seconds=expires_in),
        )

    initial_access, current_access = access(30), access(180)

    async def keycloak(request: httpx.Request) -> httpx.Response:
        nonlocal refreshes, exchanges, logouts
        if request.method == "GET":
            return httpx.Response(200, json={"keys": [public]})
        fields = parse_qs(request.content.decode())
        assert request.headers["authorization"].startswith("Basic ")
        if request.url.path.endswith("/logout"):
            assert fields["refresh_token"] == ["refresh-next"]
            logouts += 1
            return httpx.Response(204)
        if fields["grant_type"] == ["refresh_token"]:
            assert fields["refresh_token"] == ["refresh-first"]
            refreshes += 1
            await asyncio.sleep(0.05)
            return httpx.Response(
                200,
                json={
                    "access_token": current_access,
                    "refresh_token": "refresh-next",
                    "token_type": "Bearer",
                },
            )

        assert fields["grant_type"] == ["authorization_code"]
        assert fields["redirect_uri"] == [origin + "/api/web/v1/auth/callback"]
        computed = (
            base64.urlsafe_b64encode(
                hashlib.sha256(fields["code_verifier"][0].encode()).digest()
            )
            .rstrip(b"=")
            .decode()
        )
        assert challenge == computed
        exchanges += 1
        return httpx.Response(
            200,
            json={
                "access_token": initial_access,
                "refresh_token": "refresh-first",
                "id_token": token(
                    aud="productsflow-web",
                    nonce=nonce,
                    exp=now + timedelta(seconds=180),
                ),
                "token_type": "Bearer",
                "refresh_expires_in": 1200,
            },
        )

    class Orders:
        async def checkout(
            self, token: str, confirmation: CheckoutConfirmation
        ) -> tuple[Order, bool]:
            nonlocal accepted
            assert token == current_access
            assert confirmation.payment_method_token == "test-payment"
            accepted += 1
            return Order(
                order_id=order_id,
                status="pending",
                created_at=now,
                total=Money(amount_minor=200, currency="RUB"),
                failure_code=None,
                lines=[],
            ), False

    with (
        DockerContainer("redis:7-alpine")
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections")) as container
    ):
        redis_url = f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"
        async with (
            Redis.from_url(redis_url) as redis,
            httpx.AsyncClient(transport=httpx.MockTransport(keycloak)) as oauth,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=origin
            ) as browser,
        ):
            key = bytes(range(32))
            store = EncryptedSessions(redis, key)

            def sessions(storage: EncryptedSessions) -> WebSessions:
                return WebSessions(
                    oauth,
                    storage,
                    issuer=issuer,
                    jwks_url=issuer + "/protocol/openid-connect/certs",
                    public_origin=origin,
                    web_secret="test-client-secret",
                )

            app.state.web_sessions = sessions(store)
            app.state.web_orders = Orders()
            auth_url = "/api/web/v1/auth/"
            try:
                probe = await browser.get("/health/ready")
                assert probe.status_code == 200
                assert probe.json()["web_sessions"] == "ready"
                guest = await browser.get(auth_url + "session")
                assert guest.json() == {"authenticated": False, "csrf_token": None}
                invalid = await browser.get(
                    auth_url + "login", params={"return_to": "//other.invalid/"}
                )
                assert invalid.status_code == 400

                login = await browser.get(
                    auth_url + "login", params={"return_to": "/cart"}
                )
                assert login.status_code == 302
                assert login.headers["cache-control"] == "no-store"
                flow = parse_qs(urlsplit(login.headers["location"]).query)
                assert flow["code_challenge_method"] == ["S256"]
                challenge, nonce = flow["code_challenge"][0], flow["nonce"][0]
                wrong = await browser.get(
                    auth_url + "callback", params={"code": "test", "state": "invalid"}
                )
                assert wrong.status_code == 400 and exchanges == 0
                callback = await browser.get(
                    auth_url + "callback",
                    params={"code": "test", "state": flow["state"][0]},
                )
                assert (
                    callback.status_code == 302
                    and callback.headers["location"] == "/cart"
                )
                sid = browser.cookies["__Host-pf_session"]
                stored = await redis.get(store.session_key(sid))
                assert isinstance(stored, bytes)
                assert (
                    b"refresh-first" not in stored
                    and initial_access.encode() not in stored
                )

                app.state.web_sessions = sessions(
                    EncryptedSessions(redis, bytes([64]) * 32, (key,))
                )
                concurrent = await asyncio.gather(
                    *(browser.get(auth_url + "session") for _ in range(5))
                )
                assert refreshes == 1
                assert all(result.status_code == 200 for result in concurrent)
                csrf = concurrent[0].json()["csrf_token"]
                assert csrf and all(
                    result.json()["csrf_token"] == csrf for result in concurrent
                )

                checkout = "/api/web/v1/orders/checkout"
                headers = {"Idempotency-Key": str(uuid4()), "X-CSRF-Token": csrf}
                data = {
                    "cart_version": str(uuid4()),
                    "expected_total": {"amount_minor": 200, "currency": "RUB"},
                    "payment_method_token": "test-payment",
                }
                denied = await browser.post(
                    checkout,
                    headers={**headers, "Origin": "https://attacker.test"},
                    json=data,
                )
                assert denied.status_code == 403 and accepted == 0
                ordered = await browser.post(
                    checkout,
                    headers={**headers, "Origin": origin},
                    json=data,
                )
                assert ordered.status_code == 201
                assert ordered.headers["location"] == f"/api/web/v1/orders/{order_id}"

                logout = await browser.post(
                    auth_url + "logout",
                    headers={"Origin": origin, "X-CSRF-Token": csrf},
                )
                assert logout.status_code == 204 and logouts == 1
                assert "__Host-pf_session" not in browser.cookies
                assert await redis.get(store.session_key(sid)) is None
            finally:
                del app.state.web_sessions
                del app.state.web_orders


async def test_readiness_keeps_ios_available_during_redis_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = Mock(spec=Redis)
    redis.ping = AsyncMock(side_effect=RedisConnectionError("test Redis unavailable"))
    async with (
        httpx.AsyncClient() as oauth,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://storefront.test"
        ) as client,
    ):
        sessions = WebSessions(
            oauth,
            EncryptedSessions(redis, bytes(range(32))),
            issuer="https://keycloak.test/realms/productsflow",
            jwks_url="https://keycloak.test/realms/productsflow/certs",
            public_origin="https://storefront.test",
            web_secret="test-client-secret",
        )
        monkeypatch.setattr(app.state, "web_sessions", sessions, raising=False)
        monkeypatch.setattr(app.state, "profile", object(), raising=False)
        live = await client.get("/health/live")
        assert live.json() == {"status": "ok"}
        redis.ping.assert_not_awaited()

        ready = await client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {
            "status": "degraded",
            "web_sessions": "unavailable",
            "ios_bearer": "ready",
        }
        redis.ping.assert_awaited_once()
