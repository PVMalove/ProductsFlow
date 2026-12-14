import asyncio
from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis

from contracts.product import ProductView
from core.application.public_cards import (
    CardCursor,
    CardPage,
    CardQuery,
    CardSort,
    PublicCard,
)
from infrastructure.read_model.cache import CardCache, CardSourceCapacityExceeded
from infrastructure.read_model.cache_options import CardCacheOptions

pytestmark = pytest.mark.asyncio(loop_scope="session")


class Cards:
    def __init__(self) -> None:
        self.product = ProductView(uuid4(), "Drill", "", 35.25, "Tools", uuid4(), True)
        self.calls = 0
        self.list_calls = 0
        self.started = asyncio.Event()
        self.unblock = asyncio.Event()
        self.unblock.set()

    async def get_by_ids(self, product_ids: Sequence[UUID]) -> dict[UUID, PublicCard]:
        self.calls += 1
        self.started.set()
        await self.unblock.wait()
        if self.product.id not in product_ids or not self.product.is_active:
            return {}
        return {self.product.id: PublicCard(self.product, True, "sample/drill")}

    async def list(self, query: CardQuery) -> CardPage:
        self.list_calls += 1
        if query.category not in {None, self.product.category}:
            return CardPage([], None)
        return CardPage(list((await self.get_by_ids([self.product.id])).values()), None)


async def test_redis_card_cache_isolates_tenants_limits_ttl_and_skips_cursor_pages(
    redis_client: Redis,
) -> None:
    cards = Cards()
    options = CardCacheOptions(max_visibility_budget_seconds=2, ttl_jitter_seconds=0)
    cache = CardCache(redis_client, options, 2)
    tenant, other = uuid4(), uuid4()
    reader = cache.reader(cards, tenant)
    product_id = cards.product.id
    try:
        assert product_id in await reader.get_by_ids([product_id])
        assert product_id in await reader.get_by_ids([product_id])
        assert cards.calls == 1
        key = cache.key(tenant, "card", (str(product_id),))
        assert 0 < await redis_client.pttl(key) <= 2000
        cards.product = replace(cards.product, is_active=False)
        assert await cache.reader(cards, other).get_by_ids([product_id]) == {}
        assert not await redis_client.exists(
            cache.key(other, "card", (str(product_id),))
        )
        await redis_client.pexpire(key, 0)
        assert await reader.get_by_ids([product_id]) == {}

        cards.product = replace(cards.product, is_active=True)
        base = CardQuery(10, CardSort.PRICE_ASC, category="Tools")
        assert (await reader.list(base)).items
        assert (await reader.list(base)).items
        assert cards.list_calls == 1
        assert not (await reader.list(replace(base, category="tools"))).items
        cursor_page = replace(base, after=CardCursor(product_id, 35.25))
        await reader.list(cursor_page)
        await reader.list(cursor_page)
        assert cards.list_calls == 4
    finally:
        await cache.close()


async def test_cache_coordinates_replicas_and_prevents_an_expired_leader_write(
    redis_client: Redis,
) -> None:
    cards = Cards()
    cards.unblock.clear()
    tenant = uuid4()
    options = CardCacheOptions(follower_poll_ms=5, lease_duration_ms=1000)
    first = CardCache(redis_client, options, 1)
    second = CardCache(redis_client, options, 1)
    key = first.key(tenant, "card", (str(cards.product.id),))
    leader = asyncio.create_task(
        first.reader(cards, tenant).get_by_ids([cards.product.id])
    )
    try:
        async with asyncio.timeout(2):
            await cards.started.wait()
            cancelled = asyncio.create_task(
                first.reader(cards, tenant).get_by_ids([cards.product.id])
            )
            follower = asyncio.create_task(
                second.reader(cards, tenant).get_by_ids([cards.product.id])
            )
            await asyncio.sleep(0.05)
            cancelled.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled
            assert cards.calls == 1
            cards.unblock.set()
            assert await follower == await leader
            assert cards.calls == 1
        assert not await redis_client.exists(f"{key}:lock")

        await redis_client.delete(key)
        cards.started.clear()
        cards.unblock.clear()
        stale = asyncio.create_task(
            first.reader(cards, tenant).get_by_ids([cards.product.id])
        )
        async with asyncio.timeout(2):
            await cards.started.wait()
            # A successor owns the lease and has already refreshed the value.
            await redis_client.set(f"{key}:lock", "successor", px=1000)
            await redis_client.set(key, "successor-value")
            cards.unblock.set()
            assert await stale
        assert await redis_client.get(key) == "successor-value"
        assert await redis_client.get(f"{key}:lock") == "successor"
    finally:
        await first.close()
        await second.close()


async def test_redis_outage_keeps_reads_available_with_a_bounded_postgres_budget() -> (
    None
):
    redis = Redis.from_url("redis://127.0.0.1:1")
    cards = Cards()
    cards.unblock.clear()
    options = CardCacheOptions(max_concurrent_loads=1, concurrency_wait_ms=10)
    cache = CardCache(redis, options, 1)
    args = [cards.product.id]
    leader = asyncio.create_task(cache.reader(cards, uuid4()).get_by_ids(args))
    try:
        async with asyncio.timeout(2):
            await cards.started.wait()
            with pytest.raises(CardSourceCapacityExceeded):
                await cache.reader(cards, uuid4()).get_by_ids(args)
            cards.unblock.set()
            assert cards.product.id in await leader
            assert cards.product.id in await cache.reader(cards, uuid4()).get_by_ids(
                args
            )
    finally:
        await cache.close()
        await redis.aclose()
