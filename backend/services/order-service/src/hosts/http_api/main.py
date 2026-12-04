from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import grpc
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

from core.application.errors import ApplicationError
from hosts.http_api.endpoints.cart import router as cart_router
from hosts.http_api.endpoints.checkout import router as checkout_router
from hosts.http_api.endpoints.checkout_v2 import router as checkout_v2_router
from hosts.http_api.endpoints.checkout_v2 import schema as checkout_v2_schema
from hosts.http_api.endpoints.orders import router as orders_router
from hosts.http_api.session import build_sessionmaker
from infrastructure.http.catalog_client import CatalogClient
from infrastructure.rpc.catalog_client import GrpcCatalogClient
from settings import settings

configure_logging(settings.app_env, "order-service")

# Модульный уровень, не lifespan: RequestContextMiddleware принимает готовый
# экземпляр verifier'а при регистрации (app.add_middleware), до того как
# lifespan вообще запустится — тот же приём, что catalog/payment-service
# применяют.
_identity_http_client = httpx.AsyncClient(base_url=settings.order_identity_base_url)
_identity_client = IdentityClient(_identity_http_client)


async def _catalog_client(
    resources: AsyncExitStack,
) -> CatalogClient | GrpcCatalogClient:
    if not settings.order_catalog_grpc_target:
        transport = await resources.enter_async_context(
            httpx.AsyncClient(base_url=settings.order_catalog_base_url)
        )
        return CatalogClient(transport)

    root = settings.order_catalog_grpc_root_cert_path
    target = settings.order_catalog_grpc_target
    if root or settings.app_env.lower() in {"prod", "production"}:
        root_cert = Path(root).read_bytes() if root else None
        channel = grpc.aio.secure_channel(
            target, grpc.ssl_channel_credentials(root_cert)
        )
    else:
        channel = grpc.aio.insecure_channel(target)
    await resources.enter_async_context(channel)
    return GrpcCatalogClient(channel, settings.order_catalog_grpc_timeout_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as resources:
        resources.push_async_callback(_identity_http_client.aclose)
        app.state.sessionmaker = build_sessionmaker(settings.order_database_url)
        instrument_sqlalchemy_sessionmaker(
            app, app.state.sessionmaker, service_name="order-service"
        )
        instrument_sqlalchemy(app, app.state.sessionmaker)
        app.state.identity_client = _identity_client
        app.state.catalog_client = await _catalog_client(resources)
        await _identity_client.preload()
        yield


app = FastAPI(title="order-service", lifespan=lifespan)
register_error_handlers(
    app,
    service_error_type=ApplicationError,
    on_unhandled_exception=register_exception_metrics("order-service"),
)

app.add_middleware(RequestContextMiddleware, verifier=_identity_client)
register_http_metrics(app, service_name="order-service")
instrument_fastapi(app, service_name="order-service")
instrument_httpx()
app.include_router(cart_router)
app.include_router(checkout_router)
app.include_router(orders_router)
app.include_router(checkout_v2_router, include_in_schema=False)
app.include_router(checkout_v2_schema)
