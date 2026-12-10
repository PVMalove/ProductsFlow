from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from dependency_injector import providers
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from core.container import build_container
from hosts import outbox_worker
from hosts.http_api.main import create_app
from settings import settings


async def test_http_and_outbox_open_distinct_resource_groups() -> None:
    graph = build_container(settings)
    events: list[str] = []

    async def tracked(name: str, value: object) -> AsyncIterator[object]:
        events.append(f"open:{name}")
        try:
            yield value
        finally:
            events.append(f"close:{name}")

    broker = AsyncMock()
    broker.channel.side_effect = RuntimeError("broker unavailable")
    graph.engine.override(providers.Resource(tracked, "engine", None))
    graph.rabbitmq.override(providers.Resource(tracked, "rabbitmq", broker))
    graph.keycloak_http.override(providers.Resource(tracked, "keycloak", None))
    graph.profile_http.override(providers.Resource(tracked, "profile", None))
    graph.config.app_env.override("test")
    graph.config.identity_database_url.override("configured-in-test")

    engine = create_async_engine("postgresql+asyncpg://localhost/unused")
    graph.sessionmaker.override(
        providers.Resource(tracked, "sessions", async_sessionmaker(engine))
    )
    app = create_app(graph)
    async with app.router.lifespan_context(app):
        assert events == ["open:engine", "open:sessions"]
    assert events == ["open:engine", "open:sessions", "close:sessions", "close:engine"]

    await engine.dispose()

    events.clear()
    with pytest.raises(RuntimeError, match="broker unavailable"):
        await outbox_worker.main(graph)
    assert events == [
        "open:engine",
        "open:sessions",
        "open:rabbitmq",
        "close:rabbitmq",
        "close:sessions",
        "close:engine",
    ]
