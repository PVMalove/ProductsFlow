import asyncio

import pytest
from prometheus_client import CollectorRegistry, Gauge
from starlette.datastructures import Headers
from starlette.types import Message, Receive, Scope, Send

from observability.context import request_id_var
from observability.metrics import _RequestsInProgressMiddleware
from observability.middleware import RequestContextMiddleware


@pytest.mark.parametrize("cancel", [False, True])
async def test_passthrough_body_and_context_cleanup(cancel: bool) -> None:
    registry = CollectorRegistry()
    gauge = Gauge("pending", "Requests", registry=registry)
    seen: list[Message] = []
    scope: Scope = {
        "type": "http",
        "path": "/stream",
        "method": "GET",
        "headers": [(b"x-request-id", b"current")],
        "query_string": b"",
        "scheme": "http",
    }

    async def receive() -> Message:
        raise AssertionError("Middleware must not read request bodies")

    async def send(message: Message) -> None:
        assert registry.get_sample_value("pending") == 1
        assert request_id_var.get() == "current"
        seen.append(message)
        if cancel and message["type"] == "http.response.body":
            raise asyncio.CancelledError

    async def stream(scope: Scope, receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"x-request-id", b"stale")],
            }
        )
        await send({"type": "http.response.body", "body": b"one", "more_body": True})
        assert len(seen) == 2
        await send({"type": "http.response.body", "body": b"two"})

    app = _RequestsInProgressMiddleware(RequestContextMiddleware(stream), gauge)
    previous = request_id_var.set("outer")
    try:
        if cancel:
            with pytest.raises(asyncio.CancelledError):
                await app(scope, receive, send)
        else:
            await app(scope, receive, send)
        assert request_id_var.get() == "outer"
        assert registry.get_sample_value("pending") == 0
        assert Headers(scope=seen[0]).getlist("x-request-id") == ["current"]
        assert [m["body"] for m in seen[1:]] == (
            [b"one"] if cancel else [b"one", b"two"]
        )
    finally:
        request_id_var.reset(previous)
