import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import httpx
import pytest
from dependency_injector import providers
from prometheus_client import CollectorRegistry, start_http_server
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from core.container import build_container
from hosts import migrator, outbox_worker
from hosts.http_api.main import create_app
from hosts.saga_worker import __main__ as saga_worker
from settings import settings


async def test_inventory_hosts_open_and_close_only_their_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = build_container(settings)
    graph.config.inventory_saga_metrics_port.override(0)
    events: list[str] = []
    engine = create_async_engine("postgresql+asyncpg://localhost/unused")

    async def tracked(name: str, value: object) -> AsyncIterator[object]:
        events.append(f"open:{name}")
        try:
            yield value
        finally:
            events.append(f"close:{name}")
            if value is engine:
                await engine.dispose()

    broker = AsyncMock()
    broker.channel.side_effect = RuntimeError("AMQP unavailable")
    for name, value in {
        "engine": engine,
        "sessionmaker": async_sessionmaker(engine),
        "read_engine": None,
        "identity_http": AsyncMock(),
        "identity": AsyncMock(),
        "rabbitmq": broker,
        "outbox_listener": AsyncMock(),
    }.items():
        getattr(graph, name).override(providers.Resource(tracked, name, value))

    app = create_app(graph)
    http_resources = [
        "engine",
        "sessionmaker",
        "read_engine",
        "identity_http",
        "identity",
    ]
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://inventory"
        ) as client,
    ):
        for _ in range(2):
            response = await client.get("/api/v1/inventory/reservations/invalid")
            assert response.status_code == 401
            assert set(events) == {f"open:{name}" for name in http_resources}
    assert set(events[len(http_resources) :]) == {
        f"close:{name}" for name in http_resources
    }

    for worker, expected_resources in (
        (outbox_worker.main, ("engine", "rabbitmq")),
        (saga_worker.main, ("engine", "sessionmaker", "rabbitmq")),
    ):
        events.clear()
        with pytest.raises(RuntimeError, match="AMQP unavailable"):
            await worker(graph)
        assert events == [
            *(f"open:{name}" for name in expected_resources),
            *(f"close:{name}" for name in reversed(expected_resources)),
        ]

    events.clear()
    check = AsyncMock()
    monkeypatch.setattr(migrator, "check_database_connectivity", check)
    await migrator.verify_database(graph)
    check.assert_awaited_once_with(engine)
    assert events == ["open:engine", "close:engine"]


async def test_disabling_ttl_sweep_keeps_saga_consumers_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = build_container(settings)
    graph.config.inventory_reservation_sweep_enabled.override(False)
    allocated_ports: list[int] = []

    def bind_metrics(_port: int, *, registry: CollectorRegistry):
        server, thread = start_http_server(0, registry=registry)
        allocated_ports.append(server.server_port)
        return server, thread

    monkeypatch.setattr(saga_worker, "start_http_server", bind_metrics)

    broker = AsyncMock()
    ready = asyncio.Event()
    commands_started = 0

    async def consume_command(*args: object, **kwargs: object) -> None:
        assert len(args) == 3 and callable(kwargs["decode"])
        nonlocal commands_started
        commands_started += 1
        if commands_started == 3:
            ready.set()

    monkeypatch.setattr(saga_worker, "declare_topology", AsyncMock())
    monkeypatch.setattr(saga_worker, "declare_command_topology", AsyncMock())
    monkeypatch.setattr(saga_worker, "consume", AsyncMock())
    monkeypatch.setattr(saga_worker, "consume_command", consume_command)
    sweep = AsyncMock()
    monkeypatch.setattr(saga_worker.reservation_sweep, "run", sweep)

    with (
        graph.engine.override(providers.Object(None)),
        graph.sessionmaker.override(providers.Object(async_sessionmaker())),
        graph.rabbitmq.override(providers.Object(broker)),
    ):
        task = asyncio.create_task(saga_worker.main(graph))
        try:
            await asyncio.wait_for(ready.wait(), timeout=2)
            assert not task.done()
            sweep.assert_not_awaited()
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"http://127.0.0.1:{allocated_ports[0]}/metrics"
                )
            assert response.status_code == 200
            assert "inventory_ttl_sweep_expired_reservations_total 0.0" in response.text
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
