import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from dependency_injector import providers

from core.container import build_container
from hosts import (
    grpc_api,
    migrator,
    outbox_worker,
    owner_worker,
    read_model_worker,
    search_reindex,
    search_worker,
)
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

    async def fail_topology(*args: object, **_kwargs: object) -> None:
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


async def test_outbox_closes_listener_after_worker_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = build_container(settings)
    graph.config.catalog_outbox_parallel_publishers.override(1)
    graph.config.catalog_outbox_retention.enabled.override(False)
    events: list[str] = []

    @asynccontextmanager
    async def tracked(name: str, value: object) -> AsyncIterator[object]:
        events.append(f"open:{name}")
        try:
            yield value
        finally:
            events.append(f"close:{name}")

    broker = AsyncMock()
    listener = AsyncMock()
    listener.wait_for_wakeup.side_effect = asyncio.CancelledError()
    graph.engine.override(providers.Resource(tracked, "engine", None))
    graph.rabbitmq.override(providers.Resource(tracked, "rabbitmq", broker))
    graph.outbox_listener.override(providers.Resource(tracked, "listener", listener))
    monkeypatch.setattr(outbox_worker, "declare_search_events_queue", AsyncMock())
    publisher = AsyncMock()
    publisher.run_once.return_value = 0
    monkeypatch.setattr(
        outbox_worker, "LeasedOutboxPublisher", lambda *_, **__: publisher
    )

    with pytest.raises(asyncio.CancelledError):
        await outbox_worker.main(graph)

    publisher.run_once.assert_awaited_once()
    assert events == [
        "open:engine",
        "open:rabbitmq",
        "open:listener",
        "close:listener",
        "close:rabbitmq",
        "close:engine",
    ]


@pytest.mark.parametrize("job", ["bootstrap", "reindex"])
@pytest.mark.parametrize("fails", [False, True])
async def test_catalog_jobs_close_their_resource_groups(
    monkeypatch: pytest.MonkeyPatch, job: str, fails: bool
) -> None:
    graph = build_container(settings)
    events: list[str] = []

    async def tracked(name: str, value: object) -> AsyncIterator[object]:
        events.append(f"open:{name}")
        try:
            yield value
        finally:
            events.append(f"close:{name}")

    dependency_names = (
        "engine",
        "sessionmaker",
        "identity_http",
        "identity",
        "open_search",
    )
    for name in (*dependency_names, "rabbitmq", "outbox_listener"):
        getattr(graph, name).override(providers.Resource(tracked, name, object()))

    async def work(*args: object, **_kwargs: object) -> None:
        events.append("job")
        if fails:
            raise RuntimeError("job failed")

    if job == "bootstrap":
        monkeypatch.delenv("SKIP_SEED", raising=False)
        storage = AsyncMock()
        graph.storage.override(providers.Object(storage))
        monkeypatch.setattr(migrator, "seed_catalog_demo_data", work)
        run = migrator.bootstrap_storage_and_demo(graph)
        expected = ["engine", "sessionmaker", "identity_http", "identity"]
    else:
        monkeypatch.setattr(search_reindex.SearchReindexJob, "reconcile_live", work)
        run = search_reindex.run(reconcile_only=True, container=graph)
        expected = ["engine", "sessionmaker", "open_search"]

    if fails:
        with pytest.raises(RuntimeError, match="job failed"):
            await run
    else:
        await run
    assert events == [
        *(f"open:{name}" for name in expected),
        "job",
        *(f"close:{name}" for name in reversed(expected)),
    ]
    if job == "bootstrap":
        storage.ensure_bucket_exists.assert_awaited_once()


@pytest.mark.parametrize("host", ["sales", "search", "grpc"])
async def test_catalog_hosts_close_their_resource_groups_after_startup_failure(
    monkeypatch: pytest.MonkeyPatch, host: str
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
    broker.channel.side_effect = RuntimeError("startup failed")
    identity = AsyncMock()
    identity.preload.side_effect = RuntimeError("startup failed")
    for name, value in {
        "engine": None,
        "sessionmaker": None,
        "rabbitmq": broker,
        "open_search": object(),
        "identity": identity,
        "identity_http": object(),
        "redis": object(),
    }.items():
        getattr(graph, name).override(providers.Resource(tracked, name, value))

    expected = ["engine", "sessionmaker"]
    if host == "sales":
        expected.append("rabbitmq")
        run = read_model_worker.main(graph)
    elif host == "search":
        expected.extend(["open_search", "rabbitmq"])
        metrics = Mock()
        monkeypatch.setattr(
            search_worker, "start_http_server", lambda _: (metrics, None)
        )
        monkeypatch.setattr(search_worker, "poll_dlq_depth", AsyncMock())
        run = search_worker.main(graph)
    else:
        expected.extend(["identity_http", "identity", "open_search"])
        run = grpc_api.main(graph)

    with pytest.raises(RuntimeError, match="startup failed"):
        await run
    assert events == [
        *(f"open:{name}" for name in expected),
        *(f"close:{name}" for name in reversed(expected)),
    ]
    if host == "search":
        metrics.shutdown.assert_called_once()
        metrics.server_close.assert_called_once()
