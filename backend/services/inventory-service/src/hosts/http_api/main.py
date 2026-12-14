import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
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
from observability_core.metrics import configure_metrics
from prometheus_client import (
    CollectorRegistry,
    GCCollector,
    PlatformCollector,
    ProcessCollector,
)
from pymongo.errors import PyMongoError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from core.application.errors import ApplicationError
from core.container import Container, build_container, resolve, resources
from hosts.http_api.auth import build_auth
from hosts.http_api.composition import wire_http
from hosts.http_api.endpoints import inventory, inventory_v2, projections
from settings import settings


class IdentityVerifier:
    def __init__(self, container: Container) -> None:
        self._identity = container.identity

    async def verify_token(self, token: str) -> dict[str, Any]:
        identity = await resolve(self._identity)
        return await identity.verify_token(token)


def create_app(container: Container | None = None) -> FastAPI:
    graph = container if container is not None else build_container(settings)
    configure_logging(graph.config.app_env(), "inventory-service")

    registry = CollectorRegistry(auto_describe=True)
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_metrics("inventory-service")
        async with resources(
            graph.engine,
            graph.sessionmaker,
            graph.identity_http,
            graph.identity,
            graph.read_engine,
            graph.projection_reader,
        ):
            sessionmaker = await resolve(graph.sessionmaker)
            instrument_sqlalchemy_sessionmaker(
                app, sessionmaker, service_name="inventory-service", registry=registry
            )
            instrument_sqlalchemy(app, sessionmaker)
            identity = await resolve(graph.identity)
            await identity.preload()
            yield

    app = FastAPI(title="inventory-service", lifespan=lifespan)

    @app.get("/health/live", response_class=PlainTextResponse)
    async def liveness() -> PlainTextResponse:
        return PlainTextResponse("Healthy")

    @app.get("/health/ready", response_class=PlainTextResponse)
    async def readiness() -> PlainTextResponse:
        try:
            async with asyncio.timeout(5):
                engine = await resolve(graph.engine)
                async with engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
                reader = await resolve(graph.projection_reader)
                if reader is not None:
                    await reader.ping()
        except SQLAlchemyError, PyMongoError, OSError, TimeoutError:
            return PlainTextResponse("Unhealthy", status_code=503)
        return PlainTextResponse("Healthy")

    auth, admin = build_auth()
    v1 = inventory.build_router(admin, auth)
    v2, schema = inventory_v2.build_router(admin)
    projected = projections.build_router(
        auth,
        strict_freshness=graph.config.inventory_projection_strict_freshness(),
        budget_seconds=graph.config.inventory_projection_freshness_seconds(),
    )
    scope = wire_http(graph, (v1, v2, projected), auth, admin)
    register_error_handlers(
        app,
        service_error_type=ApplicationError,
        on_unhandled_exception=register_exception_metrics(
            "inventory-service", registry=registry
        ),
    )
    app.add_middleware(RequestContextMiddleware, verifier=IdentityVerifier(graph))
    app.add_middleware(scope)
    register_http_metrics(app, service_name="inventory-service", registry=registry)
    instrument_fastapi(app, service_name="inventory-service")
    instrument_httpx()
    app.include_router(v1)
    app.include_router(projected)
    app.include_router(schema)
    app.include_router(v2, include_in_schema=False)
    return app


app = create_app()
