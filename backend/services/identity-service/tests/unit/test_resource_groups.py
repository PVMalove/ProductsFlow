import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from dependency_injector import providers
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from core.container import build_container
from hosts import (
    bind_keycloak_profile,
    grpc_profile,
    keycloak_worker,
    migrator,
    outbox_worker,
)
from hosts.http_api.main import create_app
from settings import settings


async def test_http_and_outbox_open_distinct_resource_groups(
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
    graph.engine.override(providers.Resource(tracked, "engine", None))
    graph.rabbitmq.override(providers.Resource(tracked, "rabbitmq", broker))
    listener = AsyncMock()
    listener.wait_for_wakeup.side_effect = asyncio.CancelledError()
    graph.outbox_listener.override(providers.Resource(tracked, "listener", listener))
    graph.keycloak_http.override(providers.Resource(tracked, "keycloak", None))
    graph.profile_http.override(providers.Resource(tracked, "profile", None))
    graph.config.app_env.override("test")
    graph.config.identity_database_url.override("configured-in-test")

    engine = create_async_engine("postgresql+asyncpg://localhost/unused")
    graph.sessionmaker.override(
        providers.Resource(tracked, "sessions", async_sessionmaker(engine))
    )
    app = create_app(graph)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://identity"
        ) as client,
    ):
        for _ in range(2):
            response = await client.get("/health/live")
            assert response.status_code == 200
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

    events.clear()
    broker.channel.side_effect = None
    monkeypatch.setattr(
        outbox_worker, "_declare_user_event_consumer_topology", AsyncMock()
    )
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
        "open:sessions",
        "open:rabbitmq",
        "open:listener",
        "close:listener",
        "close:rabbitmq",
        "close:sessions",
        "close:engine",
    ]


@pytest.mark.parametrize("fails", [False, True])
async def test_bootstrap_closes_only_postgres_resources(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    graph = build_container(settings)
    events: list[str] = []

    async def tracked(name: str) -> AsyncIterator[object]:
        events.append(f"open:{name}")
        try:
            yield object()
        finally:
            events.append(f"close:{name}")

    for name in (
        "engine",
        "sessionmaker",
        "rabbitmq",
        "outbox_listener",
        "keycloak_http",
    ):
        getattr(graph, name).override(providers.Resource(tracked, name))
    graph.config.admin_email.override("admin@example.test")
    graph.config.admin_password.override("fixture-password")

    async def seed(*args: object, **_kwargs: object) -> None:
        events.append("seed")
        if fails:
            raise RuntimeError("seed failed")

    monkeypatch.setattr(migrator, "seed_admin_user", seed)
    if fails:
        with pytest.raises(RuntimeError, match="seed failed"):
            await migrator.seed_configured_admin(graph)
    else:
        await migrator.seed_configured_admin(graph)
    assert events == [
        "open:engine",
        "open:sessionmaker",
        "seed",
        "close:sessionmaker",
        "close:engine",
    ]


@pytest.mark.parametrize("host", ["profile", "keycloak", "bind"])
async def test_identity_hosts_use_only_their_declared_clients(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, host: str
) -> None:
    graph = build_container(settings)
    events: list[str] = []
    graph.config.app_env.override("test")
    graph.config.identity_profile_keycloak_issuer.override(
        "http://keycloak.test/realms/test"
    )
    graph.config.identity_profile_keycloak_jwks_url.override(
        "http://keycloak.test/jwks"
    )
    graph.config.identity_profile_keycloak_clients.override("catalog")
    graph.config.identity_keycloak_admin_client.override("fixture-client")
    secret_file = tmp_path / "fixture"
    secret_file.write_text("test-value")
    graph.config.identity_keycloak_admin_secret_file.override(str(secret_file))

    async def tracked(name: str, value: object) -> AsyncIterator[object]:
        events.append(f"open:{name}")
        try:
            yield value
        finally:
            events.append(f"close:{name}")

    for name in ("engine", "rabbitmq", "profile_http", "keycloak_http"):
        getattr(graph, name).override(providers.Resource(tracked, name, AsyncMock()))
    graph.sessionmaker.override(
        providers.Resource(tracked, "sessionmaker", async_sessionmaker())
    )

    expected = ["engine", "sessionmaker"]
    if host == "profile":
        expected.append("profile_http")
        monkeypatch.setattr(
            grpc_profile.IdentityClient,
            "preload",
            AsyncMock(side_effect=RuntimeError("transport failed")),
        )
        run = grpc_profile.main(graph)
    elif host == "keycloak":
        expected.append("keycloak_http")
        monkeypatch.setattr(
            keycloak_worker,
            "synchronize_one",
            AsyncMock(side_effect=RuntimeError("transport failed")),
        )
        run = keycloak_worker.main(graph)
    else:
        monkeypatch.setattr(
            bind_keycloak_profile,
            "bind_profile",
            AsyncMock(side_effect=RuntimeError("transport failed")),
        )
        run = bind_keycloak_profile.run(uuid4(), uuid4(), graph)

    with pytest.raises(RuntimeError, match="transport failed"):
        await run
    assert events == [
        *(f"open:{name}" for name in expected),
        *(f"close:{name}" for name in reversed(expected)),
    ]
