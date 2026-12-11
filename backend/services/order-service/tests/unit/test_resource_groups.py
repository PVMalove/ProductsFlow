from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from dependency_injector import providers
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from core.container import build_container
from hosts import outbox_worker
from hosts.http_api.main import create_app
from settings import settings


async def test_http_and_outbox_close_their_resource_groups() -> None:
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
        "engine": engine,
        "sessionmaker": async_sessionmaker(engine),
        "identity_http": AsyncMock(),
        "identity": AsyncMock(),
        "catalog": AsyncMock(),
        "rabbitmq": broker,
        "command_listener": AsyncMock(),
        "outbox_listener": AsyncMock(),
    }.items():
        getattr(graph, name).override(providers.Resource(tracked, name, value))

    app = create_app(graph)
    async with app.router.lifespan_context(app):
        assert events == [
            "open:engine",
            "open:sessionmaker",
            "open:identity_http",
            "open:identity",
            "open:catalog",
        ]
    assert events[5:] == [
        "close:catalog",
        "close:identity",
        "close:identity_http",
        "close:sessionmaker",
        "close:engine",
    ]

    events.clear()
    with pytest.raises(RuntimeError, match="AMQP unavailable"):
        await outbox_worker.main(graph)
    assert events == [
        "open:engine",
        "open:sessionmaker",
        "open:rabbitmq",
        "close:rabbitmq",
        "close:sessionmaker",
        "close:engine",
    ]
