"""Bounded cache for public cards and the first list page."""

import asyncio
import hashlib
import json
import random
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from uuid import UUID, uuid4

from opentelemetry.metrics import get_meter
from pydantic import TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from core.application.public_cards import CardPage, CardQuery, CardReader, PublicCard
from infrastructure.read_model.cache_options import CardCacheOptions

_CARD: TypeAdapter[PublicCard | None] = TypeAdapter(PublicCard | None)
_PAGE: TypeAdapter[CardPage] = TypeAdapter(CardPage)
_METRICS = get_meter("ProductsFlow.Catalog.ReadModel.Postgres").create_counter(
    "catalog.readmodel.cache.requests"
)
_REDIS_TIMEOUT_SECONDS = 0.15
_PUBLISH = """
    if redis.call('GET', KEYS[1]) == ARGV[1] then
        redis.call('SET', KEYS[2], ARGV[2], 'PX', ARGV[3])
        return 1
    end
    return 0
"""
_RELEASE = """
    if redis.call('GET', KEYS[1]) == ARGV[1] then
        return redis.call('DEL', KEYS[1])
    end
    return 0
"""


class CardSourceCapacityExceeded(RuntimeError):
    pass


def _record(entity: str, outcome: str) -> None:
    _METRICS.add(1, {"entity": entity, "result": outcome})


class CardCache:
    def __init__(
        self, redis: Redis, options: CardCacheOptions, registry_version: int
    ) -> None:
        self._redis = redis
        self._options = options
        self._version = f"{options.view_version}:{registry_version}"
        self._capacity = asyncio.Semaphore(options.max_concurrent_loads)
        self._fills: dict[str, asyncio.Task[bytes]] = {}

    def reader(self, source: CardReader, tenant: UUID | None) -> CardReader:
        return CachedCardReader(source, self, self._options, tenant)

    def key(self, tenant: UUID | None, entity: str, params: tuple[object, ...]) -> str:
        fields = (self._version, str(tenant) if tenant else None, entity, *params)
        digest = hashlib.sha256(
            json.dumps(fields, separators=(",", ":")).encode()
        ).hexdigest()
        return f"catalog:readmodel:python:{entity}:{{{digest}}}"

    async def close(self) -> None:
        tasks = tuple(self._fills.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _finish(self, key: str, task: asyncio.Task[bytes]) -> None:
        self._fills.pop(key, None)
        if not task.cancelled():
            task.exception()

    async def _redis_read[T](self, key: str, codec: TypeAdapter[T]) -> bytes | None:
        async with asyncio.timeout(_REDIS_TIMEOUT_SECONDS):
            cached = await self._redis.get(key)
        if not cached:
            return None
        raw = cached.encode() if isinstance(cached, str) else cached
        if len(raw) > self._options.max_cache_entry_bytes:
            return None
        try:
            codec.validate_json(raw)
        except ValidationError:
            return None
        return raw

    async def load[T](self, entity: str, source: Callable[[], Awaitable[T]]) -> T:
        try:
            async with asyncio.timeout(self._options.concurrency_wait_ms / 1000):
                await self._capacity.acquire()
        except TimeoutError:
            _record(entity, "rejected")
            raise CardSourceCapacityExceeded from None
        try:
            async with asyncio.timeout(self._options.source_timeout_seconds):
                return await source()
        except TimeoutError:
            raise CardSourceCapacityExceeded from None
        finally:
            self._capacity.release()

    def _ttl_ms(self, seconds: int) -> int:
        cap = min(seconds, self._options.max_visibility_budget_seconds)
        jitter = min(cap - 1, self._options.ttl_jitter_seconds)
        return cap * 1000 - random.randint(0, jitter * 1000)

    async def get[T](
        self,
        entity: str,
        key: str,
        codec: TypeAdapter[T],
        source: Callable[[], Awaitable[T]],
        ttl: int,
    ) -> T:
        try:
            cached = await self._redis_read(key, codec)
        except RedisError, OSError, TimeoutError:
            _record(entity, "error")
            return await self.load(entity, source)
        if cached is not None:
            _record(entity, "hit")
            return codec.validate_json(cached)

        task = self._fills.get(key)
        if task is None:
            _record(entity, "miss")
            task = asyncio.create_task(self._fill(entity, key, codec, source, ttl))
            self._fills[key] = task
            task.add_done_callback(lambda completed: self._finish(key, completed))
        else:
            _record(entity, "coalesced")
        return codec.validate_json(await asyncio.shield(task))

    async def _fill[T](
        self,
        entity: str,
        key: str,
        codec: TypeAdapter[T],
        source: Callable[[], Awaitable[T]],
        ttl: int,
    ) -> bytes:
        lock = f"{key}:lock"
        token = uuid4().hex
        leader = False
        try:
            try:
                async with asyncio.timeout(_REDIS_TIMEOUT_SECONDS):
                    leader = bool(
                        await self._redis.set(
                            lock, token, nx=True, px=self._options.lease_duration_ms
                        )
                    )
                if leader:
                    cached = await self._redis_read(key, codec)
                    if cached is not None:
                        return cached
                else:
                    async with asyncio.timeout(self._options.follower_wait_ms / 1000):
                        while True:
                            cached = await self._redis_read(key, codec)
                            if cached is not None:
                                return cached
                            await asyncio.sleep(self._options.follower_poll_ms / 1000)
            except RedisError, OSError, TimeoutError:
                _record(entity, "error")

            value = await self.load(entity, source)
            raw = codec.dump_json(value)
            if (
                leader
                and value is not None
                and len(raw) <= self._options.max_cache_entry_bytes
            ):
                with suppress(RedisError, OSError, TimeoutError):
                    async with asyncio.timeout(_REDIS_TIMEOUT_SECONDS):
                        await self._redis.eval(
                            _PUBLISH, 2, lock, key, token, raw, self._ttl_ms(ttl)
                        )
            return raw
        finally:
            if leader:
                with suppress(RedisError, OSError, TimeoutError):
                    async with asyncio.timeout(_REDIS_TIMEOUT_SECONDS):
                        await self._redis.eval(_RELEASE, 1, lock, token)


class CachedCardReader:
    def __init__(
        self,
        source: CardReader,
        cache: CardCache,
        options: CardCacheOptions,
        tenant: UUID | None,
    ) -> None:
        self._source = source
        self._cache = cache
        self._options = options
        self._tenant = tenant

    async def get_by_ids(self, product_ids: Sequence[UUID]) -> dict[UUID, PublicCard]:
        if len(product_ids) != 1:
            return await self._source.get_by_ids(product_ids)
        product_id = product_ids[0]

        async def find() -> PublicCard | None:
            return (await self._source.get_by_ids([product_id])).get(product_id)

        card = await self._cache.get(
            "card",
            self._cache.key(self._tenant, "card", (str(product_id),)),
            _CARD,
            find,
            self._options.card_ttl_seconds,
        )
        return {product_id: card} if card is not None else {}

    async def list(self, query: CardQuery) -> CardPage:
        if query.after is not None:
            _record("list", "bypass")
            return await self._source.list(query)
        key = self._cache.key(
            self._tenant,
            "list",
            (
                query.category,
                query.min_price,
                query.max_price,
                query.only_in_stock,
                query.sort,
                query.limit,
            ),
        )
        return await self._cache.get(
            "list",
            key,
            _PAGE,
            lambda: self._source.list(query),
            self._options.first_page_ttl_seconds,
        )
