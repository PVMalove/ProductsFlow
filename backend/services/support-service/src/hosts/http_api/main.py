import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from pathlib import Path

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
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker

from core.application.errors import ApplicationError
from hosts.http_api.endpoints.board import router as board_router
from hosts.http_api.endpoints.intakes import router as intake_router
from hosts.http_api.endpoints.intakes import router_v2 as intake_v2_router
from hosts.http_api.endpoints.telegram import router as telegram_router
from hosts.http_api.endpoints.tickets import router as tickets_router
from hosts.http_api.endpoints.tickets_v2 import router as tickets_v2_router
from infrastructure.audio.storage import configured_audio_storage
from infrastructure.board_signals import BoardSignals
from infrastructure.db.engine import build_engine
from infrastructure.settings import settings

configure_logging(settings.app_env, "support-service")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as resources:
        app.state.read_sessionmaker = None
        app.state.audio_storage = configured_audio_storage()
        app.state.intake_redis = None
        app.state.board_signals = None
        app.state.telegram_secret = ""
        if settings.support_telegram_webhook_secret_file:
            secret = (
                Path(settings.support_telegram_webhook_secret_file).read_text().strip()
            )
            if not secret or not secret.isascii():
                raise RuntimeError(
                    "Support Telegram webhook secret is missing or invalid"
                )
            app.state.telegram_secret = secret
        if settings.support_database_url:
            engine = build_engine(settings.support_database_url)
            resources.push_async_callback(engine.dispose)
            session_factory = async_sessionmaker(engine, expire_on_commit=False)
            app.state.sessionmaker = session_factory
            instrument_sqlalchemy_sessionmaker(
                app, session_factory, service_name="support-service"
            )
            instrument_sqlalchemy(app, session_factory)
            read_url = settings.support_read_database_url.strip()
            if read_url and read_url != settings.support_database_url.strip():
                read_engine = build_engine(read_url, read_only=True)
                resources.push_async_callback(read_engine.dispose)
                app.state.read_sessionmaker = async_sessionmaker(
                    read_engine, expire_on_commit=False
                )
        if settings.support_redis_url:
            redis = Redis.from_url(settings.support_redis_url, socket_connect_timeout=3)
            resources.push_async_callback(redis.aclose)
            app.state.intake_redis = redis
            signals = BoardSignals(redis, settings.support_board_channel)
            app.state.board_signals = signals
            listener = asyncio.create_task(signals.listen())
            try:
                yield
            finally:
                listener.cancel()
                with suppress(asyncio.CancelledError):
                    await listener
        else:
            yield


app = FastAPI(title="support-service", lifespan=lifespan)
register_error_handlers(
    app,
    service_error_type=ApplicationError,
    on_unhandled_exception=register_exception_metrics("support-service"),
)
app.add_middleware(RequestContextMiddleware)
register_http_metrics(app, service_name="support-service")
instrument_fastapi(app, service_name="support-service")
instrument_httpx()
app.include_router(tickets_router)
app.include_router(board_router)
app.include_router(telegram_router)
app.include_router(intake_router)


app.include_router(tickets_v2_router, include_in_schema=False)
app.include_router(intake_v2_router, include_in_schema=False)


@app.get("/api/v2/support/openapi.json", include_in_schema=False)
async def openapi_v2() -> dict:
    return get_openapi(
        title="ProductsFlow Support API",
        version="2",
        routes=[*tickets_v2_router.routes, *intake_v2_router.routes],
    )
