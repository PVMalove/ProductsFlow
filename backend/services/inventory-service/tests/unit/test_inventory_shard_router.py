from collections.abc import Iterator
from uuid import UUID

import pytest

from infrastructure.db.shard_router import (
    InventoryShard,
    InventoryShardMap,
    InventoryShardRouter,
    InventoryShardRoutingError,
)

_SHARDS = tuple(InventoryShard(f"shard-{index}", "test-url") for index in range(3))
_FIRST = UUID("00112233-4455-6677-8899-aabbccddeeff")
_SECOND = UUID("11111111-1111-1111-1111-111111111101")
_THIRD = UUID("11111111-1111-1111-1111-000000000002")


@pytest.mark.parametrize(
    ("product_id", "hash_value", "shard"),
    [
        (_FIRST, 5270092335665342433, "shard-0"),
        (_SECOND, 887270057376398309, "shard-2"),
        (_THIRD, 18241742867765513229, "shard-0"),
        (UUID("abcdef12-3456-7890-fedc-ba0987654321"), 18413501582867946639, "shard-0"),
    ],
)
def test_router_matches_dotnet_hash_and_bucket(
    product_id: UUID, hash_value: int, shard: str
) -> None:
    router = InventoryShardRouter(InventoryShardMap(version=1, shards=_SHARDS))
    descriptor, version = router.resolve_for_write(product_id)

    assert router.compute_stable_hash(product_id) == hash_value
    assert descriptor.shard_id == shard
    assert version == 1


def test_map_updates_fence_old_writer_and_use_explicit_new_owner() -> None:
    router = InventoryShardRouter(InventoryShardMap(version=1, shards=_SHARDS))
    old_owner = InventoryShard("shard-0", "test-url", is_writable=False)
    pins = {_FIRST: "shard-0"}
    router.update_map(InventoryShardMap(2, (old_owner, *_SHARDS[1:]), pins))
    pins[_FIRST] = "shard-1"
    with pytest.raises(InventoryShardRoutingError, match="read-only"):
        router.resolve_for_write(_FIRST)
    with pytest.raises(InventoryShardRoutingError, match="must exceed"):
        router.update_map(InventoryShardMap(1, _SHARDS))

    router.update_map(InventoryShardMap(3, _SHARDS, {_FIRST: "shard-1"}))
    assert router.current_map_version == 3
    assert router.resolve_for_write(_FIRST) == (_SHARDS[1], 3)
    with pytest.raises(ValueError, match="empty"):
        router.resolve_for_write(UUID(int=0))


def test_order_plan_uses_one_map_and_deduplicates_skus() -> None:
    router = InventoryShardRouter(InventoryShardMap(1, _SHARDS))
    assert router.resolve_order_shards([_FIRST, _FIRST]).is_single_shard

    def products() -> Iterator[UUID]:
        yield _SECOND
        router.update_map(InventoryShardMap(2, (_SHARDS[1],)))
        yield from (_THIRD, _FIRST, _FIRST, UUID(int=0))

    plan = router.resolve_order_shards(products())
    assert plan.map_version == 1
    assert plan.requires_coordinator
    assert plan.products_by_shard == {
        "shard-0": (_FIRST, _THIRD),
        "shard-2": (_SECOND,),
    }
    assert router.resolve_order_shards([_SECOND, _FIRST]).is_single_shard


@pytest.mark.parametrize(
    "shard_map",
    [
        InventoryShardMap(0, _SHARDS),
        InventoryShardMap(2, ()),
        InventoryShardMap(2, (_SHARDS[0], _SHARDS[0])),
        InventoryShardMap(2, (InventoryShard(" ", "test-url"),)),
        InventoryShardMap(2, _SHARDS, {_FIRST: "missing"}),
    ],
)
def test_invalid_maps_cannot_replace_a_working_map(
    shard_map: InventoryShardMap,
) -> None:
    router = InventoryShardRouter(InventoryShardMap(1, _SHARDS))
    with pytest.raises(InventoryShardRoutingError):
        router.update_map(shard_map)
    assert router.resolve_for_write(_FIRST) == (_SHARDS[0], 1)
