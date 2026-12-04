from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI
from kernel_platform.http.exception_handlers import register_error_handlers
from kernel_platform.security.identity_client import IdentityClient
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
from hosts.http_api.endpoints.product_images import router as product_images_router
from hosts.http_api.endpoints.products import router as products_router
from hosts.http_api.endpoints.products_v2 import router as products_v2
from hosts.http_api.endpoints.products_v2 import schema as products_v2_schema
from infrastructure.db.engine import build_engine
from infrastructure.search.cache import CachedProductSearch
from infrastructure.search.opensearch import OpenSearchProductSearch
from infrastructure.settings import settings

configure_logging(settings.app_env, "catalog-service")


class IdentityVerifier:
    def __init__(self, app: FastAPI) -> None:
        self._app = app

    async def verify_token(self, token: str) -> dict[str, Any]:
        identity: IdentityClient = self._app.state.identity_gateway
        return await identity.verify_token(token)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as resources:
        engine = build_engine(settings.catalog_database_url)
        resources.push_async_callback(engine.dispose)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        app.state.sessionmaker = session_factory
        instrument_sqlalchemy_sessionmaker(
            app, session_factory, service_name="catalog-service"
        )
        instrument_sqlalchemy(app, session_factory)
        identity_http_client = await resources.enter_async_context(
            httpx.AsyncClient(base_url=settings.catalog_identity_base_url)
        )
        identity = IdentityClient(identity_http_client)
        app.state.identity_gateway = identity
        search_index = OpenSearchProductSearch(
            base_url=settings.catalog_opensearch_url,
            index_name=settings.catalog_search_index_name,
        )
        resources.push_async_callback(search_index.close)
        redis_client: Redis = Redis.from_url(
            settings.catalog_redis_url, decode_responses=True
        )
        resources.push_async_callback(redis_client.aclose)
        app.state.product_search = CachedProductSearch(
            search_index,
            redis_client,
            ttl_seconds=settings.catalog_search_cache_ttl_seconds,
        )
        await identity.preload()
        yield


app = FastAPI(lifespan=lifespan)
register_error_handlers(
    app,
    service_error_type=ApplicationError,
    on_unhandled_exception=register_exception_metrics("catalog-service"),
)

app.add_middleware(RequestContextMiddleware, verifier=IdentityVerifier(app))
register_http_metrics(app, service_name="catalog-service")
instrument_fastapi(app, service_name="catalog-service")
instrument_httpx()
app.include_router(products_router)
app.include_router(product_images_router)
app.include_router(products_v2, include_in_schema=False)
app.include_router(products_v2_schema)
