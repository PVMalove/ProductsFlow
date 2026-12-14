import base64
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from kernel_platform.http.envelope import ApiResponse
from observability.middleware import RequestContextMiddleware
from observability.tracing import instrument_fastapi
from observability_core.metrics import configure_metrics
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from security_identity.keycloak_access import (
    KeycloakAccessVerifier,
    KeycloakExchange,
)

from contracts.catalog import (
    MAX_MONEY_MINOR,
    CatalogItem,
    ProductDetails,
    ProductSummary,
)
from core.application.catalog import (
    CatalogFailure,
    CatalogFilters,
    CatalogGateway,
    CatalogSort,
    SearchSort,
)
from core.application.order import OrderFailure
from core.application.profile import Profile, ProfileFailure, ProfileGateway
from hosts.order_routes import router as order_router
from hosts.web_auth import browser_session, clear_session_cookie
from hosts.web_auth import router as web_auth_router
from infrastructure.catalog_rpc import GrpcCatalogGateway, open_channel
from infrastructure.grpc_resilience import GrpcCallExecutor
from infrastructure.order_rpc import GrpcOrderGateway
from infrastructure.profile_rpc import KeycloakProfileGateway
from infrastructure.settings import Settings
from infrastructure.web_sessions import EncryptedSessions, WebAuthFailure, WebSessions


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    configure_metrics("storefront-service")
    token = Path(settings.storefront_catalog_token_file).read_text().strip()
    if not token:
        raise RuntimeError("Storefront Catalog service token is empty")
    production = settings.app_env.lower() in {"prod", "production"}
    async with AsyncExitStack() as stack:
        channel = await stack.enter_async_context(
            open_channel(
                settings.storefront_catalog_grpc_target,
                settings.storefront_catalog_ca_file,
                production=production,
            )
        )
        app.state.catalog = GrpcCatalogGateway(
            channel,
            token,
            settings.storefront_catalog_timeout_seconds,
            search_timeout=settings.storefront_search_timeout_seconds,
            executor=GrpcCallExecutor.configured("catalog", settings),
        )
        customer = await _customer_gateways(stack, settings, production)
        app.state.profile = customer.ios_profile
        app.state.orders = customer.ios_orders
        app.state.web_profile = customer.web_profile
        app.state.web_orders = customer.web_orders
        app.state.web_sessions = customer.web_sessions
        yield


@dataclass(frozen=True)
class CustomerGateways:
    ios_profile: ProfileGateway | None = None
    ios_orders: GrpcOrderGateway | None = None
    web_profile: ProfileGateway | None = None
    web_orders: GrpcOrderGateway | None = None
    web_sessions: WebSessions | None = None


async def _open_web_sessions(
    stack: AsyncExitStack, http: httpx.AsyncClient, settings: Settings
) -> WebSessions | None:
    origin = settings.storefront_web_public_origin
    sources = (
        origin,
        settings.storefront_web_redis_url,
        settings.storefront_web_secret_file,
        settings.storefront_web_cipher_file,
        settings.storefront_web_previous_cipher_files,
    )
    if not any(sources):
        return None
    url = urlsplit(origin)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or url.path not in ("", "/")
        or not all(sources[:4])
    ):
        raise RuntimeError(
            "Web requires a trusted HTTPS origin, Redis, and secret files"
        )
    secret = Path(settings.storefront_web_secret_file).read_text().strip()
    if not secret:
        raise RuntimeError("Storefront Web client secret is empty")

    def cipher_key(path: str) -> bytes:
        key = base64.b64decode(Path(path).read_bytes().strip(), validate=True)
        if len(key) != 32:
            raise RuntimeError("Storefront Web requires 32-byte AES keys")
        return key

    previous = tuple(
        cipher_key(path)
        for value in settings.storefront_web_previous_cipher_files.split(",")
        if (path := value.strip())
    )
    redis = Redis.from_url(settings.storefront_web_redis_url, socket_timeout=3)
    stack.push_async_callback(redis.aclose)
    storage = EncryptedSessions(
        redis, cipher_key(settings.storefront_web_cipher_file), previous
    )
    return WebSessions(
        http,
        storage,
        issuer=settings.storefront_keycloak_issuer,
        jwks_url=settings.storefront_keycloak_jwks_url,
        public_origin=origin,
        web_secret=secret,
    )


async def _customer_gateways(
    stack: AsyncExitStack, settings: Settings, production: bool
) -> CustomerGateways:
    issuer = settings.storefront_keycloak_issuer
    jwks = settings.storefront_keycloak_jwks_url
    secret_file = settings.storefront_keycloak_secret_file
    if not any(
        (
            issuer,
            jwks,
            secret_file,
            settings.storefront_order_grpc_target,
            settings.storefront_web_public_origin,
            settings.storefront_web_redis_url,
            settings.storefront_web_secret_file,
            settings.storefront_web_cipher_file,
        )
    ):
        return CustomerGateways()
    schemes = {"https"} if production else {"https", "http"}
    if not secret_file or any(
        (url := urlsplit(value)).scheme not in schemes
        or not url.hostname
        or url.username is not None
        or url.fragment
        or url.query
        for value in (issuer, jwks)
    ):
        raise RuntimeError(
            "Storefront customer APIs require trusted Keycloak configuration"
        )
    secret = Path(secret_file).read_text().strip()
    if not secret:
        raise RuntimeError("Storefront Keycloak client secret is empty")
    http = await stack.enter_async_context(
        httpx.AsyncClient(timeout=settings.storefront_keycloak_timeout_seconds)
    )
    channel = await stack.enter_async_context(
        open_channel(
            settings.storefront_profile_grpc_target,
            settings.storefront_profile_ca_file,
            production=production,
        )
    )

    profile_executor = GrpcCallExecutor.configured("identity-profile", settings)

    def profile_for(client: str) -> ProfileGateway:
        return KeycloakProfileGateway(
            http,
            channel,
            issuer=issuer,
            jwks_url=jwks,
            client_secret=secret,
            timeout=settings.storefront_profile_timeout_seconds,
            authorized_party=client,
            executor=profile_executor,
        )

    ios_profile = profile_for("productsflow-ios")
    web = await _open_web_sessions(stack, http, settings)
    web_profile = profile_for("productsflow-web") if web else None
    if not settings.storefront_order_grpc_target:
        return CustomerGateways(
            ios_profile=ios_profile, web_profile=web_profile, web_sessions=web
        )
    order_channel = await stack.enter_async_context(
        open_channel(
            settings.storefront_order_grpc_target,
            settings.storefront_order_ca_file,
            production=production,
        )
    )
    order_exchange = KeycloakExchange(
        http,
        issuer=issuer,
        jwks_url=jwks,
        client_id="productsflow-bff",
        client_secret=secret,
        audience="order-api",
        scope="order-access",
    )

    order_executor = GrpcCallExecutor.configured("order", settings)

    def orders_for(client: str, profile: ProfileGateway) -> GrpcOrderGateway:
        source = KeycloakAccessVerifier(
            http,
            issuer=issuer,
            jwks_url=jwks,
            audience="productsflow-bff",
            authorized_party=client,
            scope="bff-access",
        )
        return GrpcOrderGateway(
            order_channel,
            source,
            order_exchange,
            profile,
            settings.storefront_order_timeout_seconds,
            mutation_timeout=settings.storefront_order_mutation_timeout_seconds,
            checkout_timeout=settings.storefront_checkout_timeout_seconds,
            executor=order_executor,
        )

    return CustomerGateways(
        ios_profile=ios_profile,
        ios_orders=orders_for("productsflow-ios", ios_profile),
        web_profile=web_profile,
        web_sessions=web,
        web_orders=orders_for("productsflow-web", web_profile) if web_profile else None,
    )


def _catalog(request: Request) -> CatalogGateway:
    gateway: CatalogGateway = request.app.state.catalog
    return gateway


CatalogDI = Annotated[CatalogGateway, Depends(_catalog)]


class Filters(BaseModel):
    category: str | None = Field(default=None, min_length=1, max_length=100)
    min_price_minor: int | None = Field(default=None, ge=0, le=MAX_MONEY_MINOR)
    max_price_minor: int | None = Field(default=None, ge=0, le=MAX_MONEY_MINOR)
    limit: int = Field(default=20, ge=1, le=50)
    after: str | None = Field(default=None, min_length=1, max_length=512)

    def to_query(self) -> CatalogFilters:
        if (
            self.min_price_minor is not None
            and self.max_price_minor is not None
            and self.min_price_minor > self.max_price_minor
        ):
            raise CatalogFailure("invalid_price_range", 400)
        return CatalogFilters(
            self.category,
            self.min_price_minor,
            self.max_price_minor,
            self.limit,
            self.after,
        )


class ListFilters(Filters):
    sort: CatalogSort = CatalogSort.NEWEST
    only_in_stock: bool = False


class SearchFilters(Filters):
    q: str = Field(min_length=1, max_length=128)
    sort: SearchSort = SearchSort.RELEVANCE


router = APIRouter()


@router.get("/catalog/products")
async def list_products(
    filters: Annotated[ListFilters, Query()], catalog: CatalogDI
) -> ApiResponse[list[CatalogItem]]:
    page = await catalog.list_products(
        filters.to_query(), filters.sort, only_in_stock=filters.only_in_stock
    )
    return ApiResponse(data=page.items, meta={"next_cursor": page.next_cursor})


@router.get("/catalog/products/{product_id}")
async def get_product(
    product_id: UUID, catalog: CatalogDI
) -> ApiResponse[ProductDetails]:
    if not product_id.int:
        raise CatalogFailure("invalid_product_id", 400)
    return ApiResponse(data=await catalog.get_product(product_id))


@router.get("/catalog/search")
async def search(
    filters: Annotated[SearchFilters, Query()], catalog: CatalogDI
) -> ApiResponse[list[ProductSummary]]:
    query = filters.q.strip()
    if not query:
        raise CatalogFailure("invalid_query", 400)
    page = await catalog.search(query, filters.to_query(), filters.sort)
    return ApiResponse(data=page.items, meta={"next_cursor": page.next_cursor})


_ERRORS = {
    "invalid_request": "Некорректные параметры запроса.",
    "invalid_price_range": "Некорректный диапазон цен.",
    "invalid_product_id": "Некорректный идентификатор товара.",
    "invalid_query": "Некорректный поисковый запрос.",
    "product_not_found": "Товар не найден.",
}


app = FastAPI(title="ProductsFlow Storefront", lifespan=lifespan)
app.add_middleware(RequestContextMiddleware)
instrument_fastapi(app, "storefront-service")


@app.exception_handler(CatalogFailure)
async def catalog_error(_request: Request, error: CatalogFailure) -> JSONResponse:
    return JSONResponse(
        status_code=error.status,
        content={
            "error": {
                "code": error.code,
                "message": _ERRORS.get(error.code, "Витрина временно недоступна."),
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(
    request: Request, error: RequestValidationError
) -> JSONResponse:
    if request.url.path.startswith(
        (
            "/api/ios/v1/orders",
            "/api/ios/v1/cart",
            "/api/web/v1/orders",
            "/api/web/v1/cart",
        )
    ):
        if any(item["loc"][0] == "body" for item in error.errors()):
            return await order_error(request, OrderFailure("invalid_body", 422))
        return await order_error(request, OrderFailure("invalid_request", 400))
    return await catalog_error(request, CatalogFailure("invalid_request", 400))


@app.get("/health/live", include_in_schema=False)
async def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", include_in_schema=False)
async def ready(request: Request) -> dict[str, str]:
    sessions: WebSessions | None = getattr(request.app.state, "web_sessions", None)
    web_ready = sessions is not None and await sessions.is_ready()
    ios_ready = getattr(request.app.state, "profile", None) is not None
    return {
        "status": "ok" if web_ready else "degraded",
        "web_sessions": "ready" if web_ready else "unavailable",
        "ios_bearer": "ready" if ios_ready else "unavailable",
    }


@app.exception_handler(OrderFailure)
async def order_error(_request: Request, error: OrderFailure) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if error.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        status_code=error.status,
        headers=headers,
        content={
            "error": {
                "code": error.code,
                "message": "Не удалось выполнить запрос к заказу.",
            }
        },
    )


@app.exception_handler(WebAuthFailure)
async def web_auth_error(_request: Request, error: WebAuthFailure) -> JSONResponse:
    response = JSONResponse(
        status_code=error.status,
        headers={"Cache-Control": "no-store"},
        content={
            "error": {"code": error.code, "message": "Сессия веб-витрины недоступна."}
        },
    )
    if error.code == "logout_upstream_unavailable":
        clear_session_cookie(response)
    return response


@app.exception_handler(ProfileFailure)
async def profile_error(_request: Request, error: ProfileFailure) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if error.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        status_code=error.status,
        headers=headers,
        content={"error": {"code": error.code, "message": "Профиль недоступен."}},
    )


@app.get("/api/ios/v1/me")
async def get_profile(request: Request, response: Response) -> ApiResponse[Profile]:
    authorization = request.headers.getlist("authorization")
    if len(authorization) != 1:
        raise ProfileFailure("invalid_token", 401)
    scheme, _, token = authorization[0].partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 8192:
        raise ProfileFailure("invalid_token", 401)
    profile: ProfileGateway | None = getattr(request.app.state, "profile", None)
    if profile is None:
        raise ProfileFailure("profile_unavailable", 503)
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await profile.get_current(token))


app.include_router(router, prefix="/api/web/v1")
app.include_router(router, prefix="/api/ios/v1")


@app.get("/api/web/v1/me")
async def web_profile(request: Request, response: Response) -> ApiResponse[Profile]:
    _, session = await browser_session(request, require_csrf=False)
    gateway: ProfileGateway | None = getattr(request.app.state, "web_profile", None)
    if gateway is None:
        raise ProfileFailure("profile_unavailable", 503)
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=await gateway.get_current(session.access_token))


app.include_router(order_router, prefix="/api/ios/v1")
app.include_router(order_router, prefix="/api/web/v1")
app.include_router(web_auth_router)
