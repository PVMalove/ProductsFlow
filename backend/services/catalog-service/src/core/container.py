"""Composition root for Catalog hosts."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from inspect import isawaitable
from typing import TypeVar

import aio_pika
import httpx
from aio_pika.abc import AbstractRobustConnection
from dependency_injector import containers, providers
from persistence_postgres.outbox.listener import OutboxListener, to_asyncpg_dsn
from redis.asyncio import Redis
from security_identity.identity_client import IdentityClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.commands import (
    ActivateProductCommandHandler,
    CreateProductCommandHandler,
    DeactivateProductCommandHandler,
    DeleteProductCommandHandler,
    DeleteProductImageCommandHandler,
    UpdateProductCommandHandler,
    UpsertProductImageCommandHandler,
)
from core.application.product_image_lifecycle import ProductImageLifecycle
from core.application.queries import (
    GetCheckoutQuoteQueryHandler,
    GetProductAuditQueryHandler,
    GetProductImageQueryHandler,
    GetProductQueryHandler,
    ListProductsQueryHandler,
    SearchProductsQueryHandler,
)
from infrastructure.db.audit import SqlProductAuditReader
from infrastructure.db.engine import build_engine
from infrastructure.db.owner_read_model import SqlOwnerReadModel
from infrastructure.db.product_repository import ProductRepository
from infrastructure.db.unit_of_work import SqlCatalogUnitOfWork
from infrastructure.identity_gateway import IdentityGatewayAdapter
from infrastructure.read_model.routing import card_shard_router
from infrastructure.search.cache import CachedProductSearch
from infrastructure.search.opensearch import OpenSearchProductSearch
from infrastructure.settings import Settings
from infrastructure.sqlserver.audit import SqlServerProductAuditReader
from infrastructure.sqlserver.engine import build_sqlserver_engine
from infrastructure.sqlserver.owners import SqlServerOwnerReadModel
from infrastructure.sqlserver.product_repository import SqlServerProductRepository
from infrastructure.storage import S3Storage

T = TypeVar("T")


async def resolve(provider: providers.Provider[T]) -> T:
    value = provider()
    return await value if isawaitable(value) else value


@asynccontextmanager
async def resources(*group: providers.BaseResource) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        for resource in group:
            active: providers.Provider = resource
            while active.last_overriding is not None:
                active = active.last_overriding
            if isinstance(active, providers.BaseResource):
                stack.push_async_callback(_shutdown, active)
            await resolve(resource)
        yield


async def _shutdown(resource: providers.BaseResource) -> None:
    result = resource.shutdown()
    if isawaitable(result):
        await result


async def _engine(
    url: str, pool_size: int, max_overflow: int, pool_recycle: int
) -> AsyncIterator[AsyncEngine]:
    engine = build_engine(
        url, pool_size=pool_size, max_overflow=max_overflow, pool_recycle=pool_recycle
    )
    try:
        yield engine
    finally:
        await engine.dispose()


async def _session(
    sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with sessions() as session:
        yield session


async def _identity_http(url: str) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=url) as client:
        yield client


async def _search(
    base_url: str, index_name: str
) -> AsyncIterator[OpenSearchProductSearch]:
    index = OpenSearchProductSearch(base_url=base_url, index_name=index_name)
    try:
        yield index
    finally:
        await index.close()


async def _redis(url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(url, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


async def _rabbitmq(url: str) -> AsyncIterator[AbstractRobustConnection]:
    connection = await aio_pika.connect_robust(url)
    async with connection:
        yield connection


async def _outbox_listener(url: str) -> AsyncIterator[OutboxListener]:
    async with OutboxListener(to_asyncpg_dsn(url)) as listener:
        yield listener


class Container(containers.DeclarativeContainer):
    config = providers.Configuration()
    options = providers.Dependency(instance_of=Settings)
    card_router = providers.Resource(card_shard_router, options, read_replicas=True)
    engine = providers.Resource(
        _engine,
        config.catalog_database_url,
        config.db_pool_size,
        config.db_max_overflow,
        config.db_pool_recycle,
    )
    read_model_engine = providers.Resource(
        _engine, config.catalog_read_model_database_url, 1, 0, config.db_pool_recycle
    )
    sessionmaker = providers.Resource(
        async_sessionmaker, engine, expire_on_commit=False
    )
    request_session = providers.ContextLocalResource(_session, sessionmaker)

    identity_http = providers.Resource(_identity_http, config.catalog_identity_base_url)
    identity = providers.Resource(IdentityClient, identity_http)
    identity_gateway = providers.Factory(IdentityGatewayAdapter, identity)
    open_search = providers.Resource(
        _search, config.catalog_opensearch_url, config.catalog_search_index_name
    )
    redis = providers.Resource(_redis, config.catalog_redis_url)
    search = providers.Resource(
        CachedProductSearch,
        open_search,
        redis,
        ttl_seconds=config.catalog_search_cache_ttl_seconds,
    )
    storage = providers.Singleton(
        S3Storage,
        config.minio_endpoint,
        config.minio_public_endpoint,
        config.minio_root_user,
        config.minio_root_password,
    )
    rabbitmq = providers.Resource(_rabbitmq, config.catalog_amqp_url)
    outbox_listener = providers.Resource(_outbox_listener, config.catalog_database_url)

    uow = providers.Factory(SqlCatalogUnitOfWork, request_session)
    products = providers.Factory(ProductRepository, request_session)
    owners = providers.Factory(SqlOwnerReadModel, request_session)
    writable_owners = providers.Factory(
        SqlOwnerReadModel, request_session, lock_for_write=True
    )
    audit = providers.Factory(SqlProductAuditReader, request_session)
    create_product = providers.Factory(
        CreateProductCommandHandler, uow, writable_owners, identity_gateway
    )
    update_product = providers.Factory(
        UpdateProductCommandHandler, uow, identity_gateway
    )
    activate_product = providers.Factory(
        ActivateProductCommandHandler, uow, identity_gateway
    )
    deactivate_product = providers.Factory(
        DeactivateProductCommandHandler, uow, identity_gateway
    )
    delete_product = providers.Factory(
        DeleteProductCommandHandler, uow, identity_gateway
    )
    list_products = providers.Factory(
        ListProductsQueryHandler, products, storage, config.minio_bucket_name_product
    )
    search_products = providers.Factory(
        SearchProductsQueryHandler,
        search,
        products,
        storage,
        config.minio_bucket_name_product,
    )
    get_product = providers.Factory(
        GetProductQueryHandler, products, owners, identity_gateway
    )
    get_quote = providers.Factory(GetCheckoutQuoteQueryHandler, products, owners)
    get_audit = providers.Factory(
        GetProductAuditQueryHandler, products, audit, identity_gateway
    )
    images = providers.Factory(
        ProductImageLifecycle,
        uow,
        identity_gateway,
        storage,
        config.minio_bucket_name_product,
    )
    upsert_image = providers.Factory(UpsertProductImageCommandHandler, images)
    delete_image = providers.Factory(DeleteProductImageCommandHandler, images)
    get_image = providers.Factory(
        GetProductImageQueryHandler,
        products,
        owners,
        identity_gateway,
        storage,
        config.minio_bucket_name_product,
    )


async def _sqlserver_engine(options: Settings) -> AsyncIterator[AsyncEngine]:
    engine = build_sqlserver_engine(options)
    try:
        yield engine
    finally:
        await engine.dispose()


def build_worker_container(settings: Settings) -> Container:
    if settings.catalog_sqlserver_database_url:
        return _build_sqlserver_container(settings)
    return build_container(settings)


def _build_sqlserver_container(settings: Settings) -> Container:
    graph = build_container(settings)
    graph.engine.override(providers.Resource(_sqlserver_engine, settings))
    return graph


def build_sqlserver_http_container(settings: Settings) -> Container:
    graph = _build_sqlserver_container(settings)
    graph.products.override(
        providers.Factory(SqlServerProductRepository, graph.request_session)
    )
    graph.uow.override(
        providers.Factory(
            SqlCatalogUnitOfWork, graph.request_session, products=graph.products
        )
    )
    graph.owners.override(
        providers.Factory(SqlServerOwnerReadModel, graph.request_session)
    )
    graph.writable_owners.override(
        providers.Factory(
            SqlServerOwnerReadModel, graph.request_session, lock_for_write=True
        )
    )
    graph.audit.override(
        providers.Factory(SqlServerProductAuditReader, graph.request_session)
    )
    return graph


def build_container(settings: Settings) -> Container:
    container = Container()
    container.options.override(providers.Object(settings))
    container.config.from_pydantic(settings)
    return container
