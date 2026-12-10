from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from dependency_injector import providers

from core.container import build_container
from hosts import migrator, ticket_worker
from hosts.http_api.main import create_app
from infrastructure.settings import settings


async def test_support_api_bootstrap_and_worker_open_only_owned_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    graph.config.support_database_url.override("configured-in-test")
    graph.rabbitmq.override(providers.Resource(tracked, "rabbitmq", broker))
    graph.config.support_read_database_url.override("")
    graph.config.support_redis_url.override("")
    graph.engine.override(providers.Resource(tracked, "engine", None))
    graph.audio_storage.override(providers.Resource(tracked, "audio", None))
    graph.whisper_http.override(providers.Resource(tracked, "whisper", None))

    app = create_app(graph)
    async with app.router.lifespan_context(app):
        assert events == ["open:audio", "open:engine"]
    assert events == ["open:audio", "open:engine", "close:engine", "close:audio"]

    def check_configuration_only(engine: object) -> None:
        raise AssertionError("Missing database engine must fail first")

    monkeypatch.setattr(
        migrator, "check_database_connectivity", check_configuration_only
    )
    events.clear()
    with pytest.raises(RuntimeError, match="SUPPORT_DATABASE_URL"):
        await migrator.check_configured_database(graph)
    assert events == ["open:engine", "close:engine"]

    events.clear()
    with pytest.raises(RuntimeError, match="broker unavailable"):
        await ticket_worker.main(graph)
    assert events == ["open:engine", "open:rabbitmq", "close:rabbitmq", "close:engine"]
