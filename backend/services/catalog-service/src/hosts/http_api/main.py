from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI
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
from core.container import (
    Container,
    build_container,
    build_sqlserver_http_container,
    resolve,
    resources,
)
from hosts.http_api.auth import build_auth
from hosts.http_api.composition import wire_http
from hosts.http_api.endpoints import (
    cards,
    health,
    product_images,
    products,
    products_v2,
)
from hosts.http_api.tenancy import build_tenant_dependency
from infrastructure.settings import settings


class IdentityVerifier:
    def __init__(self, container: Container) -> None:
        self._identity = container.identity

    async def verify_token(self, token: str) -> dict[str, Any]:
        identity = await resolve(self._identity)
        return await identity.verify_token(token)


def create_app(container: Container | None = None) -> FastAPI:
    if container is not None:
        graph = container
    elif settings.catalog_sqlserver_database_url:
        graph = build_sqlserver_http_container(settings)
    else:
        graph = build_container(settings)
    configure_logging(graph.config.app_env(), "catalog-service")

    registry = CollectorRegistry(auto_describe=True)
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with resources(
            graph.engine,
            *(
                (graph.read_model_engine,)
                if graph.config.catalog_read_model_database_url()
                else ()
            ),
            *(
                (graph.card_router,)
                if graph.config.catalog_read_model_database_url()
                or graph.config.catalog_read_model_sharding()
                else ()
            ),
            graph.sessionmaker,
            graph.identity_http,
            graph.identity,
            graph.open_search,
            graph.redis,
            graph.search,
        ):
            sessionmaker = await resolve(graph.sessionmaker)
            instrument_sqlalchemy_sessionmaker(
                app, sessionmaker, service_name="catalog-service", registry=registry
            )
            instrument_sqlalchemy(app, sessionmaker)
            identity = await resolve(graph.identity)
            await identity.preload()
            yield

    app = FastAPI(lifespan=lifespan)
    auth = build_auth()
    bind_tenant = build_tenant_dependency(graph)
    tenant_dependencies = [Depends(bind_tenant)]
    v1 = products.build_router(auth)
    images = product_images.build_router(auth)
    v2, schema = products_v2.build_router(auth)
    scope = wire_http(
        graph,
        (v1, images, v2),
        auth.required,
        auth.optional,
        auth.writable,
    )
    register_error_handlers(
        app,
        service_error_type=ApplicationError,
        on_unhandled_exception=register_exception_metrics(
            "catalog-service", registry=registry
        ),
    )
    app.add_middleware(RequestContextMiddleware, verifier=IdentityVerifier(graph))
    app.add_middleware(scope)
    register_http_metrics(app, service_name="catalog-service", registry=registry)
    instrument_fastapi(app, service_name="catalog-service")
    instrument_httpx()
    app.include_router(v1, dependencies=tenant_dependencies)
    app.include_router(
        cards.build_router(graph, auth), dependencies=tenant_dependencies
    )
    app.include_router(images, dependencies=tenant_dependencies)
    app.include_router(v2, dependencies=tenant_dependencies, include_in_schema=False)
    app.include_router(schema)
    app.include_router(health.build_router(graph))
    return app


app = create_app()
