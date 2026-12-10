from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from dependency_injector import providers

from core.container import build_container
from hosts import owner_worker
from infrastructure.settings import settings


async def test_owner_worker_shuts_down_only_opened_resources_when_topology_fails(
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

    graph.engine.override(providers.Resource(tracked, "engine", object()))
    graph.sessionmaker.override(providers.Resource(tracked, "sessions", object()))
    graph.rabbitmq.override(providers.Resource(tracked, "rabbitmq", AsyncMock()))
    graph.open_search.override(providers.Resource(tracked, "search", object()))

    async def fail_topology(*args: object, **kwargs: object) -> None:
        raise RuntimeError("topology unavailable")

    monkeypatch.setattr(owner_worker, "declare_topology", fail_topology)
    with pytest.raises(RuntimeError, match="topology unavailable"):
        await owner_worker.main(graph)
    assert events == [
        "open:engine",
        "open:sessions",
        "open:rabbitmq",
        "close:rabbitmq",
        "close:sessions",
        "close:engine",
    ]
