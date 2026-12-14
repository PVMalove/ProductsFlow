from collections.abc import AsyncIterator

import grpc
import pytest
import pytest_asyncio
from kernel_platform.resilience import CircuitBreaker, CircuitState

from infrastructure import grpc_resilience
from infrastructure.catalog_rpc import open_channel
from infrastructure.grpc_resilience import (
    GrpcCallExecutor,
    GrpcCircuitOpen,
    ReadRetryBudget,
)

_TRACE = "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01"


@pytest_asyncio.fixture
async def rpc_server() -> AsyncIterator[tuple[grpc.aio.Channel, list[dict[str, str]]]]:
    metadata: list[dict[str, str]] = []

    async def call(request: bytes, context: grpc.aio.ServicerContext) -> bytes:
        metadata.append(dict(context.invocation_metadata()))
        if request == b"unavailable" or (request == b"retry" and len(metadata) == 1):
            await context.abort(grpc.StatusCode.UNAVAILABLE, "retry")
        if request == b"missing":
            await context.abort(grpc.StatusCode.NOT_FOUND, "missing")
        return b"ok"

    server = grpc.aio.server()
    server.add_generic_rpc_handlers(
        (
            grpc.method_handlers_generic_handler(
                "productsflow.test", {"Call": grpc.unary_unary_rpc_method_handler(call)}
            ),
        )
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with open_channel(f"127.0.0.1:{port}", "", production=False) as channel:
            yield channel, metadata
    finally:
        await server.stop(0)


async def test_reads_retry_once_with_trace_context_and_a_shared_budget(
    rpc_server: tuple[grpc.aio.Channel, list[dict[str, str]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        grpc_resilience, "inject_trace_context", lambda: {"traceparent": _TRACE}
    )
    channel, metadata = rpc_server
    call = channel.unary_unary("/productsflow.test/Call")
    executor = GrpcCallExecutor(CircuitBreaker("catalog"), ReadRetryBudget())
    headers = (("authorization", "Bearer example"),)
    assert (
        await executor.execute(
            call, b"retry", timeout=1, metadata=headers, retry_read=True
        )
        == b"ok"
    )
    with pytest.raises(grpc.aio.AioRpcError):
        await executor.execute(
            call, b"unavailable", timeout=1, metadata=headers, retry_read=True
        )
    assert len(metadata) == 3
    assert all(item["traceparent"] == _TRACE for item in metadata)
    assert all(item["authorization"] == "Bearer example" for item in metadata)


async def test_writes_are_never_retried_and_open_circuits_probe_after_cooldown(
    rpc_server: tuple[grpc.aio.Channel, list[dict[str, str]]],
) -> None:
    channel, metadata = rpc_server
    call = channel.unary_unary("/productsflow.test/Call")
    now = 0.0

    def clock() -> float:
        return now

    breaker = CircuitBreaker("order", threshold=1, break_seconds=5, clock=clock)
    executor = GrpcCallExecutor(breaker, ReadRetryBudget(clock=clock))
    with pytest.raises(grpc.aio.AioRpcError) as unavailable:
        await executor.execute(
            call, b"unavailable", timeout=1, metadata=(), retry_read=False
        )
    assert unavailable.value.code() == grpc.StatusCode.UNAVAILABLE
    assert breaker.state == CircuitState.OPEN
    with pytest.raises(GrpcCircuitOpen):
        await executor.execute(call, b"ok", timeout=1, metadata=(), retry_read=True)
    assert len(metadata) == 1

    now = 5
    with pytest.raises(grpc.aio.AioRpcError) as not_found:
        await executor.execute(
            call, b"missing", timeout=1, metadata=(), retry_read=True
        )
    assert not_found.value.code() == grpc.StatusCode.NOT_FOUND
    assert breaker.state == CircuitState.CLOSED
    assert len(metadata) == 2

    with pytest.raises(GrpcCircuitOpen):
        await executor.execute(
            call, b"unavailable", timeout=1, metadata=(), retry_read=True
        )
    assert len(metadata) == 3


def test_retry_budget_releases_capacity_when_the_window_expires() -> None:
    now = 0.0

    def clock() -> float:
        return now

    budget = ReadRetryBudget(clock=clock)
    budget.record_read()
    assert budget.consume()
    assert not budget.consume()
    now = 10.001
    budget.record_read()
    assert budget.consume()
    assert not ReadRetryBudget(ratio=0).consume()
