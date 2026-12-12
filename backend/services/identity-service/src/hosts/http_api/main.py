from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from kernel_platform.http.exception_handlers import register_error_handlers
from observability.db_metrics import instrument_sqlalchemy_sessionmaker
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
from hosts.http_api.composition import wire_http
from hosts.http_api.endpoints import (
    auth,
    health,
    jwks,
    keycloak_reconciliations,
    users,
    users_v2,
)
from hosts.http_api.security import build_auth
from hosts.logging_config import configure_logging
from infrastructure.security.keys import validate_prod_key
from settings import Settings, settings


def create_app(container: Container | None = None) -> FastAPI:
    graph = container if container is not None else build_container(settings)
    configure_logging(graph.config.app_env())
    registry = CollectorRegistry(auto_describe=True)
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        options = Settings(**graph.config())
        validate_prod_key(options)
        if not options.identity_database_url:
            raise RuntimeError("IDENTITY_DATABASE_URL must be configured")
        async with resources(graph.engine, graph.sessionmaker):
            sessions = await resolve(graph.sessionmaker)
            instrument_sqlalchemy_sessionmaker(
                app, sessions, service_name="identity-service", registry=registry
            )
            instrument_sqlalchemy(app, sessions)
            yield

    app = FastAPI(lifespan=lifespan)
    required, admin = build_auth()
    public_keys = jwks.build_router()
    login = auth.build_router()
    users_v1 = users.build_router(required, admin)
    reconciliations = keycloak_reconciliations.build_router(admin)
    v2, schema = users_v2.build_router(required, admin, reconciliations)
    scope = wire_http(
        graph, (public_keys, login, users_v1, reconciliations, v2), required, admin
    )
    register_error_handlers(
        app,
        service_error_type=ApplicationError,
        on_unhandled_exception=register_exception_metrics(
            "identity-service", registry=registry
        ),
    )
    app.add_middleware(RequestContextMiddleware, verifier=graph.token_verifier())
    app.add_middleware(scope)
    register_http_metrics(app, service_name="identity-service", registry=registry)
    instrument_fastapi(app, service_name="identity-service")
    instrument_httpx()
    app.include_router(health.build_router(graph))
    app.include_router(public_keys)
    app.include_router(login)
    app.include_router(users_v1)
    app.include_router(v2, include_in_schema=False)
    app.include_router(schema)
    return app


app = create_app()
