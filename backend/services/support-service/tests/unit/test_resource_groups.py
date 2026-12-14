import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from unittest.mock import AsyncMock

import httpx
import pytest
from dependency_injector import providers

from core.container import Container, build_container
from hosts import intake_worker, migrator, telegram_worker, ticket_worker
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
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://support"
        ) as client,
    ):
        for _ in range(2):
            response = await client.get("/api/v1/tickets")
            assert response.status_code == 401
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


@pytest.mark.parametrize("worker", [intake_worker.main, telegram_worker.main])
async def test_support_workers_reject_missing_database_before_opening_resources(
    worker: Callable[[Container], Awaitable[None]],
) -> None:
    graph = build_container(settings)
    graph.config.support_database_url.override("")

    async def unexpected() -> AsyncIterator[None]:
        pytest.fail("Worker opened an engine without configuration")
        yield

    graph.engine.override(providers.Resource(unexpected))
    with pytest.raises(RuntimeError, match="SUPPORT_DATABASE_URL"):
        await worker(graph)


@pytest.mark.parametrize("worker", ["intake", "telegram"])
async def test_support_workers_close_their_client_groups_on_cancellation(
    monkeypatch: pytest.MonkeyPatch, worker: str
) -> None:
    graph = build_container(settings)
    graph.config.support_database_url.override("configured-in-test")
    graph.config.support_telegram_bot_token_file.override("configured-token-file")
    events: list[str] = []

    async def tracked(name: str) -> AsyncIterator[object]:
        events.append(f"open:{name}")
        try:
            yield object()
        finally:
            events.append(f"close:{name}")

    intake_resources = [
        "audio_storage",
        "intake_redis",
        "whisper_http",
        "intake_telegram_http",
    ]
    telegram_resources = ["redis", "board_signals", "telegram_http"]
    for name in (
        "engine",
        "sessionmaker",
        "rabbitmq",
        *intake_resources,
        *telegram_resources,
    ):
        getattr(graph, name).override(providers.Resource(tracked, name))
    graph.telegram_bot.override(providers.Object(object()))
    graph.intake_telegram_bot.override(providers.Object(object()))

    cancel = AsyncMock(side_effect=asyncio.CancelledError)
    if worker == "intake":
        monkeypatch.setattr(intake_worker, "expire_uploads", cancel)
        run = intake_worker.main(graph)
        resources = ["engine", "sessionmaker", *intake_resources]
    else:
        monkeypatch.setattr(telegram_worker, "prune_updates", cancel)
        run = telegram_worker.main(graph)
        resources = ["engine", "sessionmaker", *telegram_resources]

    with pytest.raises(asyncio.CancelledError):
        await run
    cancel.assert_awaited_once()
    assert events == [
        *(f"open:{name}" for name in resources),
        *(f"close:{name}" for name in reversed(resources)),
    ]
