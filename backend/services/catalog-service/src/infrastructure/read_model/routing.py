"""Resolve Catalog read and projection pools from one versioned registry."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass
from uuid import UUID

from asyncpg import PostgresError
from opentelemetry import metrics
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from infrastructure.read_model.routing_options import CardShardEndpoint
from infrastructure.settings import Settings

logger = logging.getLogger(__name__)
_meter = metrics.get_meter("ProductsFlow.Catalog.ReadModel.Postgres", "1.0.0")
_routes = _meter.create_counter("catalog.readmodel.route.requests", unit="{request}")
_replica_lag = _meter.create_histogram(
    "catalog.readmodel.replica_lag.seconds", unit="s"
)
_LAG_PROBE = text("""
    SELECT CASE WHEN pg_is_in_recovery() THEN
        COALESCE(EXTRACT(EPOCH FROM (now() - pg_last_xact_replay_timestamp())), 0)
    ELSE 0 END::double precision
    """)


class CatalogShardUnassigned(ValueError):
    pass


class CatalogFallbackCapacityExceeded(RuntimeError):
    pass


@dataclass(slots=True)
class _Shard:
    primary: AsyncEngine
    replica: AsyncEngine | None
    replica_lag_seconds: float = float("inf")


class CardShardRouter:
    def __init__(self, options: Settings, shards: dict[str, _Shard]) -> None:
        self._options = options
        self._shards = shards
        self._registry = options.catalog_read_model_sharding
        self._fallback = asyncio.Semaphore(
            options.catalog_read_model_max_primary_fallback_concurrency
        )

    @property
    def sharding_enabled(self) -> bool:
        return self._registry is not None

    def _shard_id(self, tenant_id: UUID | None) -> str:
        if self._registry is None:
            return "default"
        if tenant_id is None:
            return self._registry.legacy_shard_id
        assigned = self._registry.tenant_assignments.get(tenant_id)
        if assigned is None:
            raise CatalogShardUnassigned(
                "Catalog tenant shard is unassigned in registry "
                f"{self._registry.registry_version}"
            )
        return assigned

    def ensure_assignment(self, tenant_id: UUID | None) -> None:
        self._shard_id(tenant_id)

    def primary_for(self, tenant_id: UUID | None) -> async_sessionmaker[AsyncSession]:
        return async_sessionmaker(self._shards[self._shard_id(tenant_id)].primary)

    def primaries(self) -> tuple[AsyncEngine, ...]:
        return tuple(shard.primary for shard in self._shards.values())

    @asynccontextmanager
    async def read(self, tenant_id: UUID | None) -> AsyncIterator[AsyncSession]:
        shard_id = self._shard_id(tenant_id)
        shard = self._shards[shard_id]
        engine = shard.primary
        target = "primary"
        if shard.replica is not None:
            if (
                shard.replica_lag_seconds
                <= self._options.catalog_read_model_max_replica_lag_seconds
            ):
                target = "replica"
                engine = shard.replica
            else:
                target = "fallback"
        _routes.add(1, {"shard": shard_id, "target": target})
        if target == "fallback":
            try:
                async with asyncio.timeout(
                    self._options.catalog_read_model_primary_fallback_wait_timeout_ms
                    / 1000
                ):
                    await self._fallback.acquire()
            except TimeoutError:
                _routes.add(1, {"shard": shard_id, "target": "rejected"})
                raise CatalogFallbackCapacityExceeded from None
        try:
            async with AsyncSession(engine) as session:
                yield session
        finally:
            if target == "fallback":
                self._fallback.release()

    async def _probe(self, shard_id: str, shard: _Shard) -> None:
        if shard.replica is None:
            return
        try:
            async with asyncio.timeout(2), shard.replica.connect() as connection:
                lag = await connection.scalar(_LAG_PROBE)
        except SQLAlchemyError, PostgresError, OSError, TimeoutError:
            shard.replica_lag_seconds = float("inf")
            logger.warning("Catalog read replica probe failed for shard %s", shard_id)
        else:
            shard.replica_lag_seconds = max(0.0, float(lag))
            _replica_lag.record(shard.replica_lag_seconds, {"shard": shard_id})

    async def probe_replicas(self) -> None:
        async with asyncio.TaskGroup() as tasks:
            for shard_id, shard in self._shards.items():
                if shard.replica is not None:
                    tasks.create_task(self._probe(shard_id, shard))

    async def _monitor(self) -> None:
        while True:
            await asyncio.sleep(
                self._options.catalog_read_model_replica_probe_interval_seconds
            )
            await self.probe_replicas()


def _engine(
    url: SecretStr, options: Settings, max_pool: int | None, *, replica: bool = False
) -> AsyncEngine:
    server_settings = {}
    if replica:
        server_settings["default_transaction_read_only"] = "on"
    try:
        endpoint = make_url(url.get_secret_value())
    except ArgumentError, ValueError:
        raise ValueError("Invalid Catalog read model database URL") from None
    if endpoint.drivername != "postgresql+asyncpg":
        raise ValueError("Catalog read model endpoints require postgresql+asyncpg")
    return create_async_engine(
        endpoint,
        pool_pre_ping=True,
        pool_size=max_pool or options.catalog_read_model_pool_size,
        max_overflow=0,
        pool_timeout=options.catalog_read_model_command_timeout_seconds,
        pool_recycle=options.db_pool_recycle,
        connect_args={
            "command_timeout": options.catalog_read_model_command_timeout_seconds,
            "server_settings": server_settings,
        },
        hide_parameters=True,
    )


@asynccontextmanager
async def card_shard_router(
    options: Settings, *, read_replicas: bool = False
) -> AsyncIterator[CardShardRouter]:
    registry = options.catalog_read_model_sharding
    endpoints = (
        registry.shards
        if registry is not None
        else {
            "default": CardShardEndpoint(
                primary_url=SecretStr(options.catalog_read_model_database_url),
                replica_url=options.catalog_read_model_replica_url,
            )
        }
    )
    async with AsyncExitStack() as stack:
        shards: dict[str, _Shard] = {}
        for shard_id, config in endpoints.items():
            primary = _engine(config.primary_url, options, config.max_pool_size)
            stack.push_async_callback(primary.dispose)
            replica = None
            if (
                read_replicas
                and config.replica_url
                and config.replica_url.get_secret_value()
            ):
                replica = _engine(
                    config.replica_url, options, config.max_pool_size, replica=True
                )
                stack.push_async_callback(replica.dispose)
            shards[shard_id] = _Shard(primary, replica)

        router = CardShardRouter(options, shards)
        if any(shard.replica is not None for shard in shards.values()):
            await router.probe_replicas()
            monitor = asyncio.create_task(router._monitor())
            try:
                yield router
            finally:
                monitor.cancel()
                with suppress(asyncio.CancelledError):
                    await monitor
        else:
            yield router
