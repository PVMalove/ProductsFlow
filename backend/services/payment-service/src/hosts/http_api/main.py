from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from kernel_platform.http.exception_handlers import register_error_handlers
from observability.db_metrics import instrument_sqlalchemy_sessionmaker
from observability.formatters import configure_logging
from observability.metrics import register_exception_metrics, register_http_metrics
from observability.middleware import RequestContextMiddleware
from observability.tracing import (
    instrument_fastapi,
    instrument_httpx,
    instrument_sqlalchemy,
)
from prometheus_client import (
    CollectorRegistry,
    GCCollector,
    PlatformCollector,
    ProcessCollector,
)

from core.application.errors import ApplicationError
from core.container import Container, build_container, resolve, resources
from hosts.http_api.auth import build_auth
from hosts.http_api.composition import wire_http
from hosts.http_api.endpoints import payments
from settings import settings


class IdentityVerifier:
    def __init__(self, container: Container) -> None:
        self._identity = container.identity

    async def verify_token(self, token: str) -> dict[str, Any]:
        identity = await resolve(self._identity)
        return await identity.verify_token(token)


def create_app(container: Container | None = None) -> FastAPI:
    graph = container if container is not None else build_container(settings)
    configure_logging(graph.config.app_env(), "payment-service")

    registry = CollectorRegistry(auto_describe=True)
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with resources(
            graph.psp,
            graph.engine,
            graph.sessionmaker,
            graph.identity_http,
            graph.identity,
        ):
            sessionmaker = await resolve(graph.sessionmaker)
            instrument_sqlalchemy_sessionmaker(
                app, sessionmaker, service_name="payment-service", registry=registry
            )
            instrument_sqlalchemy(app, sessionmaker)
            identity = await resolve(graph.identity)
            await identity.preload()
            yield

    app = FastAPI(title="payment-service", lifespan=lifespan)
    auth = build_auth()
    router = payments.build_router(auth)
    scope = wire_http(graph, (router,), auth)
    register_error_handlers(
        app,
        service_error_type=ApplicationError,
        on_unhandled_exception=register_exception_metrics(
            "payment-service", registry=registry
        ),
    )
    app.add_middleware(RequestContextMiddleware, verifier=IdentityVerifier(graph))
    app.add_middleware(scope)
    register_http_metrics(app, service_name="payment-service", registry=registry)
    instrument_fastapi(app, service_name="payment-service")
    instrument_httpx()
    app.include_router(router)
    return app


app = create_app()
