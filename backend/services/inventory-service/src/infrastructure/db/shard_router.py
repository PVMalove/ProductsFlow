"""Plan Inventory writes against a versioned snapshot of shard ownership."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from threading import Lock
from types import MappingProxyType
from uuid import UUID


class InventoryShardRoutingError(RuntimeError):
    """The shard map or its write permissions reject this route."""


@dataclass(frozen=True, slots=True)
class InventoryShard:
    shard_id: str
    primary_database_url: str = field(repr=False)
    is_writable: bool = True


@dataclass(frozen=True, slots=True)
class InventoryShardMap:
    version: int
    shards: tuple[InventoryShard, ...]
    pinned_products: Mapping[UUID, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "pinned_products", MappingProxyType(dict(self.pinned_products))
        )


@dataclass(frozen=True, slots=True)
class InventoryOrderShardPlan:
    map_version: int
    products_by_shard: Mapping[str, tuple[UUID, ...]]

    @property
    def is_single_shard(self) -> bool:
        return len(self.products_by_shard) <= 1

    @property
    def requires_coordinator(self) -> bool:
        return len(self.products_by_shard) > 1


class InventoryShardRouter:
    def __init__(self, shard_map: InventoryShardMap) -> None:
        self._lock = Lock()
        self._shards = self._index_shards(shard_map)
        self._map = shard_map

    @property
    def current_map_version(self) -> int:
        with self._lock:
            return self._map.version

    def update_map(self, shard_map: InventoryShardMap) -> None:
        shards = self._index_shards(shard_map)
        with self._lock:
            if shard_map.version <= self._map.version:
                raise InventoryShardRoutingError(
                    f"Map version {shard_map.version} must exceed {self._map.version}"
                )
            self._map = shard_map
            self._shards = shards

    def resolve_for_write(self, product_id: UUID) -> tuple[InventoryShard, int]:
        if not product_id.int:
            raise ValueError("Product ID must not be empty")
        with self._lock:
            shard = self._resolve(product_id, self._map, self._shards)
            if not shard.is_writable:
                raise InventoryShardRoutingError(
                    f"Shard {shard.shard_id!r} for SKU {product_id} is read-only"
                )
            return shard, self._map.version

    def resolve_order_shards(
        self, product_ids: Iterable[UUID]
    ) -> InventoryOrderShardPlan:
        with self._lock:
            shard_map, shards = self._map, self._shards

        products: dict[str, list[UUID]] = defaultdict(list)
        for product_id in sorted({item for item in product_ids if item.int}):
            shard = self._resolve(product_id, shard_map, shards)
            products[shard.shard_id].append(product_id)
        return InventoryOrderShardPlan(
            map_version=shard_map.version,
            products_by_shard=MappingProxyType(
                {shard_id: tuple(ids) for shard_id, ids in products.items()}
            ),
        )

    @staticmethod
    def compute_stable_hash(product_id: UUID) -> int:
        # UUID.bytes_le matches Guid.TryWriteBytes in the .NET router.
        value = 14695981039346656037
        for byte in product_id.bytes_le:
            value = ((value ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
        return value

    @staticmethod
    def _resolve(
        product_id: UUID,
        shard_map: InventoryShardMap,
        shards: Mapping[str, InventoryShard],
    ) -> InventoryShard:
        pinned = shard_map.pinned_products.get(product_id)
        if pinned is not None:
            return shards[pinned]
        index = InventoryShardRouter.compute_stable_hash(product_id) % len(
            shard_map.shards
        )
        return shard_map.shards[index]

    @staticmethod
    def _index_shards(shard_map: InventoryShardMap) -> dict[str, InventoryShard]:
        if shard_map.version < 1 or not shard_map.shards:
            raise InventoryShardRoutingError(
                "A positive map version and at least one shard are required"
            )
        shards: dict[str, InventoryShard] = {}
        for shard in shard_map.shards:
            if not shard.shard_id.strip():
                raise InventoryShardRoutingError("Shard ID must not be empty")
            if shard.shard_id in shards:
                raise InventoryShardRoutingError(
                    f"Duplicate shard ID {shard.shard_id!r}"
                )
            shards[shard.shard_id] = shard
        for product_id, shard_id in shard_map.pinned_products.items():
            if shard_id not in shards:
                raise InventoryShardRoutingError(
                    f"Pinned shard {shard_id!r} for SKU {product_id} "
                    f"is missing in map {shard_map.version}"
                )
        return shards
