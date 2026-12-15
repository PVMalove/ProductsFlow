import pytest
from dependency_injector import providers
from fastapi.testclient import TestClient

from core.container import build_container
from hosts.http_api.main import create_app
from infrastructure import storage as storage_module
from infrastructure.settings import settings


def test_app_starts_without_invoking_minio_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Достаточно синтаксически валидного URL — create_async_engine() не
    # подключается сразу, но парсить его обязана (прецедент: identity-service's
    # tests/unit/test_main.py). Настоящий settings.catalog_database_url
    # заполняется только через env/.env, поэтому нельзя полагаться на
    # окружение по умолчанию — пустой дефолт поднимет ArgumentError раньше,
    # чем lifespan вообще дойдёт до проверки MinIO, которую доказывает этот тест.
    monkeypatch.setattr(
        settings,
        "catalog_database_url",
        "postgresql+asyncpg://catalog:catalog@localhost/catalog",
    )

    def _fail_if_constructed(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(
            "S3Storage must not be constructed during catalog-service startup"
        )

    monkeypatch.setattr(storage_module.S3Storage, "__init__", _fail_if_constructed)

    graph = build_container(settings)
    graph.rabbitmq.override(providers.Resource(_fail_if_constructed))
    graph.outbox_listener.override(providers.Resource(_fail_if_constructed))
    with TestClient(create_app(graph)):
        pass


def test_health_during_database_outage() -> None:
    graph = build_container(settings)

    def unavailable() -> None:
        raise ConnectionError("offline")

    graph.engine.override(providers.Callable(unavailable))
    client = TestClient(create_app(graph))
    try:
        assert client.get("/health/live").json() == {"status": "ok"}
        assert client.get("/health/ready").status_code == 503
    finally:
        client.close()
