from asyncio import Event, create_task, wait_for

from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse, Response
from starlette.testclient import TestClient
from starlette.types import Receive, Scope, Send

from observability.hardening import WebHardeningOptions, harden_web_app
from observability.http_cache import apply_public_cache, compute_weak_etag
from observability.rate_limit import RateLimitMiddleware, RateLimits, RatePolicy


def test_public_cache_returns_304_and_disables_cache_for_authorized_requests() -> None:
    tag = compute_weak_etag("abc")
    assert tag == 'W/"BA7816BF8F01CFEA"'
    headers = Headers({"if-none-match": f'"other", {tag.removeprefix("W/")}'})
    cached = apply_public_cache(
        headers,
        Response(),
        etag=tag,
        max_age_seconds=30,
        stale_while_revalidate_seconds=60,
        vary_by_authorization=True,
    )
    assert cached is not None and cached.status_code == 304
    assert cached.headers["vary"] == "Accept-Encoding, Authorization"

    private = Response()
    assert (
        apply_public_cache(
            Headers({"authorization": "Bearer test", "if-none-match": "*"}),
            private,
            etag=tag,
            max_age_seconds=30,
            stale_while_revalidate_seconds=60,
            vary_by_authorization=True,
        )
        is None
    )
    assert private.headers["cache-control"] == "private, no-store"
    assert "etag" not in private.headers


def test_named_policy_is_applied_over_global_limit_and_resets() -> None:
    tick = 0.0

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await PlainTextResponse("ok")(scope, receive, send)

    def select_policy(scope: Scope) -> RatePolicy | None:
        return RatePolicy.SEARCH if scope.get("path") == "/search" else None

    wrapped = RateLimitMiddleware(
        app,
        limits=RateLimits(per_minute=3, policies={RatePolicy.SEARCH: 1}),
        select_policy=select_policy,
        clock=lambda: tick,
    )
    client = TestClient(wrapped)
    assert client.get("/search").status_code == 200
    limited = client.get("/search")
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "60"
    assert limited.json()["code"] == "rate_limit_exceeded"
    assert client.get("/other").status_code == 200
    assert client.get("/other").status_code == 429
    assert (
        TestClient(wrapped, client=("different-client", 123)).get("/search").status_code
        == 200
    )
    assert client.get("/health/ready").status_code == 200
    tick += 60
    assert client.get("/search").status_code == 200


def test_hardening_trusts_forwarded_headers_only_from_configured_proxies() -> None:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        client = scope.get("client")
        assert client
        await PlainTextResponse(f"{scope['scheme']} {client[0]} " + ("test" * 200))(
            scope, receive, send
        )

    wrapped = harden_web_app(
        app,
        WebHardeningOptions(
            enable_rate_limiting=False,
            trusted_proxy_networks=("10.0.0.0/8",),
        ),
    )
    headers = {
        "x-forwarded-for": "203.0.113.5, 203.0.113.6",
        "x-forwarded-proto": "http, https",
        "accept-encoding": "br, gzip",
    }
    trusted = TestClient(wrapped, client=("10.0.0.4", 123)).get("/", headers=headers)
    assert trusted.headers["content-encoding"] == "br"
    assert trusted.text.startswith("https 203.0.113.6 ")
    headers["accept-encoding"] = "br;q=0, gzip"
    untrusted = TestClient(wrapped, client=("198.51.100.1", 123)).get(
        "/", headers=headers
    )
    assert untrusted.headers["content-encoding"] == "gzip"
    assert untrusted.text.startswith("http 198.51.100.1 ")


async def test_rate_limit_queues_in_order_and_rejects_overflow(
    monkeypatch: MonkeyPatch,
) -> None:
    tick = 0.0
    asleep, rollover = Event(), Event()

    async def advance(delay: float) -> None:
        assert delay == 60
        asleep.set()
        await rollover.wait()

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await PlainTextResponse("ok")(scope, receive, send)

    monkeypatch.setattr("observability.rate_limit.sleep", advance)
    wrapped = RateLimitMiddleware(
        app, limits=RateLimits(per_minute=1, queue_limit=1), clock=lambda: tick
    )
    async with AsyncClient(
        transport=ASGITransport(app=wrapped), base_url="http://test"
    ) as client:
        assert (await client.get("/")).status_code == 200
        queued = create_task(client.get("/"))
        try:
            await wait_for(asleep.wait(), timeout=1)
            assert (await client.get("/")).status_code == 429
            tick += 60
        finally:
            rollover.set()
            response = await wait_for(queued, timeout=1)
        assert response.status_code == 200
