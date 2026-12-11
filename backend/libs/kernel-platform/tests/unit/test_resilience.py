import httpx
import pytest

from kernel_platform.resilience import (
    CircuitBreaker,
    CircuitOpen,
    CircuitState,
    ResilientTransport,
)


async def test_retries_reads_but_does_not_replay_writes() -> None:
    requests: list[str] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        requests.append(request.method)
        status = 200 if requests == ["GET", "GET"] else 503
        return httpx.Response(status, headers={"retry-after": "0"})

    transport = ResilientTransport(
        httpx.MockTransport(upstream), CircuitBreaker("test")
    )
    async with httpx.AsyncClient(
        transport=transport, base_url="http://upstream"
    ) as client:
        assert (await client.get("/")).status_code == 200
        assert (await client.post("/", json={"test": True})).status_code == 503
    assert requests == ["GET", "GET", "POST"]


async def test_stale_response_cannot_close_open_circuit_and_only_one_probe_passes() -> (
    None
):
    now = [0.0]
    breaker = CircuitBreaker("test", threshold=1, clock=lambda: now[0])
    stale = breaker.acquire()
    failure = breaker.acquire()
    assert stale is not None and failure is not None
    breaker.complete(failure, failed=True)
    breaker.complete(stale, failed=False)
    assert breaker.state is CircuitState.OPEN

    transport = ResilientTransport(
        httpx.MockTransport(lambda _: httpx.Response(200)), breaker
    )
    async with httpx.AsyncClient(
        transport=transport, base_url="http://upstream"
    ) as client:
        with pytest.raises(CircuitOpen):
            await client.get("/")
        now[0] = 16.0
        probe = breaker.acquire()
        assert probe is not None and breaker.state is CircuitState.HALF_OPEN
        assert breaker.acquire() is None
        breaker.complete(probe, failed=False)
        assert (await client.get("/")).status_code == 200
    assert breaker.state is CircuitState.CLOSED
