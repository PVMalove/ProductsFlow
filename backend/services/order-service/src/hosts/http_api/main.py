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
from hosts.http_api.endpoints import cart, checkout, checkout_v2, health, orders
from settings import settings


class IdentityVerifier:
    def __init__(self, container: Container) -> None:
        self._identity = container.identity

    async def verify_token(self, token: str) -> dict[str, Any]:
        identity = await resolve(self._identity)
        return await identity.verify_token(token)


def create_app(container: Container | None = None) -> FastAPI:
    graph = container if container is not None else build_container(settings)
    configure_logging(graph.config.app_env(), "order-service")

    registry = CollectorRegistry(auto_describe=True)
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with resources(
            graph.engine,
            graph.sessionmaker,
            graph.identity_http,
            graph.identity,
            graph.catalog,
        ):
            sessionmaker = await resolve(graph.sessionmaker)
            instrument_sqlalchemy_sessionmaker(
                app, sessionmaker, service_name="order-service", registry=registry
            )
            instrument_sqlalchemy(app, sessionmaker)
            identity = await resolve(graph.identity)
            await identity.preload()
            yield

    app = FastAPI(title="order-service", lifespan=lifespan)
    auth, active_user = build_auth()
    cart_router = cart.build_router(auth)
    checkout_router = checkout.build_router(active_user)
    orders_router = orders.build_router(active_user)
    v2, schema = checkout_v2.build_router(active_user)
    routers = (cart_router, checkout_router, orders_router)
    scope = wire_http(graph, (*routers, v2), auth, active_user)
    register_error_handlers(
        app,
        service_error_type=ApplicationError,
        on_unhandled_exception=register_exception_metrics(
            "order-service", registry=registry
        ),
    )
    app.add_middleware(RequestContextMiddleware, verifier=IdentityVerifier(graph))
    app.add_middleware(scope)
    register_http_metrics(app, service_name="order-service", registry=registry)
    instrument_fastapi(app, service_name="order-service")
    instrument_httpx()
    for router in routers:
        app.include_router(router)
    app.include_router(v2, include_in_schema=False)
    app.include_router(schema)
    app.include_router(health.build_router(graph))
    return app


app = create_app()
