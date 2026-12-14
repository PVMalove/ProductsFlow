from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import httpx
import pytest
from dependency_injector import providers
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from core.container import build_container
from hosts import migrator, outbox_worker
from hosts.http_api.main import create_app
from hosts.saga_worker import __main__ as saga_worker
from settings import settings


@pytest.mark.parametrize("environment", ["", "prod", "Production"])
async def test_psp_guard_runs_before_other_resources(environment: str) -> None:
    graph = build_container(settings)
    graph.config.app_env.override(environment)

    def unexpected() -> object:
        raise AssertionError("PostgreSQL must stay closed when PSP is unavailable")

    graph.engine.override(providers.Resource(unexpected))
    app = create_app(graph)
    with pytest.raises(RuntimeError, match="MockPspAdapter"):
        async with app.router.lifespan_context(app):
            pytest.fail("Payment API cannot start")
    with pytest.raises(RuntimeError, match="MockPspAdapter"):
        await saga_worker.main(graph)


async def test_payment_hosts_open_and_close_only_their_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = build_container(settings)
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
        "psp": object(),
        "engine": engine,
        "sessionmaker": async_sessionmaker(engine),
        "identity_http": AsyncMock(),
        "identity": AsyncMock(),
        "rabbitmq": broker,
        "outbox_listener": AsyncMock(),
    }.items():
        getattr(graph, name).override(providers.Resource(tracked, name, value))

    app = create_app(graph)
    http_resources = ["psp", "engine", "sessionmaker", "identity_http", "identity"]
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://payment"
        ) as client,
    ):
        for _ in range(2):
            response = await client.get("/api/v1/payments/lookup/request-key")
            assert response.status_code == 401
            assert events == [f"open:{name}" for name in http_resources]
    assert events[len(http_resources) :] == [
        f"close:{name}" for name in reversed(http_resources)
    ]

    for worker, opened in (
        (outbox_worker.main, ["engine", "sessionmaker", "rabbitmq"]),
        (saga_worker.main, ["psp", "engine", "sessionmaker", "rabbitmq"]),
    ):
        events.clear()
        with pytest.raises(RuntimeError, match="AMQP unavailable"):
            await worker(graph)
        assert events == [
            *(f"open:{name}" for name in opened),
            *(f"close:{name}" for name in reversed(opened)),
        ]

    events.clear()
    check = AsyncMock()
    monkeypatch.setattr(migrator, "check_database_connectivity", check)
    await migrator.verify_database(graph)
    check.assert_awaited_once_with(engine)
    assert events == ["open:engine", "close:engine"]
