from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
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

from core.application.errors import ApplicationError
from core.container import Container, build_container, resolve, resources
from hosts.http_api.auth import build_auth
from hosts.http_api.composition import wire_http
from hosts.http_api.endpoints import (
    board,
    health,
    intakes,
    telegram,
    tickets,
    tickets_v2,
)
from infrastructure.settings import settings


def create_app(container: Container | None = None) -> FastAPI:
    graph = container if container is not None else build_container(settings)
    configure_logging(graph.config.app_env(), "support-service")
    registry = CollectorRegistry(auto_describe=True)
    registry.register(graph.cqrs_metrics())
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_metrics("support-service")
        async with resources(
            graph.audio_storage,
            graph.telegram_secret,
            graph.engine,
            graph.read_engine,
            graph.sessionmaker,
            graph.redis,
            graph.board_signals,
            graph.board_listener,
        ):
            sessions = await resolve(graph.sessionmaker)
            if sessions.kw["bind"] is not None:
                instrument_sqlalchemy_sessionmaker(
                    app, sessions, service_name="support-service", registry=registry
                )
                instrument_sqlalchemy(app, sessions)
            yield

    app = FastAPI(title="support-service", lifespan=lifespan)
    verify, actor = build_auth()
    intake, intake_v2, intake_actor = intakes.build_router()
    v1, v2 = tickets.build_router(actor), tickets_v2.build_router(actor)
    boards, tg = board.build_router(), telegram.build_router(actor)
    scope = wire_http(
        graph, (v1, v2, intake, intake_v2, boards, tg), verify, actor, intake_actor
    )
    register_error_handlers(
        app,
        service_error_type=ApplicationError,
        on_unhandled_exception=register_exception_metrics(
            "support-service", registry=registry
        ),
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(scope)
    register_http_metrics(app, service_name="support-service", registry=registry)
    instrument_fastapi(app, service_name="support-service")
    instrument_httpx()
    for router in (v1, boards, tg, intake, health.build_router(graph)):
        app.include_router(router)
    app.include_router(v2, include_in_schema=False)
    app.include_router(intake_v2, include_in_schema=False)

    @app.get("/api/v2/support/openapi.json", include_in_schema=False)
    async def openapi_v2() -> dict:
        return get_openapi(
            title="ProductsFlow Support API",
            version="2",
            routes=[*v2.routes, *intake_v2.routes],
        )

    return app


app = create_app()
