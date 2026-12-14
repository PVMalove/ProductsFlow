import asyncio
import json
import uuid
from datetime import UTC, datetime

import httpx
from kernel_platform.pagination import Page, PageInfo

from contracts.product import ProductView
from core.application.search_cursor import (
    ProductSortOption,
    SearchCursor,
    encode_search_cursor,
    resolve_search_sort,
)
from core.application.search_snapshot import (
    ProductSearchSnapshot,
    ProductSearchTombstone,
)
from core.application.tenant_scope import get_catalog_tenant
from infrastructure.metrics.search_metrics import observe_opensearch_latency

_SORT_CLAUSES: dict[ProductSortOption, list[dict[str, str]]] = {
    ProductSortOption.RELEVANCE: [{"_score": "desc"}, {"id": "asc"}],
    ProductSortOption.PRICE_ASC: [{"price": "asc"}, {"id": "asc"}],
    ProductSortOption.PRICE_DESC: [{"price": "desc"}, {"id": "asc"}],
    ProductSortOption.NEWEST: [{"created_at": "desc"}, {"id": "asc"}],
}


# Legacy documents stored the product revision as the OpenSearch external version.
# Once migrated, product and owner changes advance independent source fields.
_APPLY_PRODUCT = """
if (ctx.op != 'create' && ctx._source.tenant_id != params.tenant_id) {
    ctx.op = 'none';
    return;
}
def revision = ctx._source.search_revision;
if (revision == null && ctx.op != 'create') {
    revision = ctx._version;
    ctx._source.search_revision = revision;
}
boolean changed = false;
if (revision == null || revision < params.revision) {
    if (params.deleted) { ctx._source.clear(); }
    ctx._source.putAll(params.product);
    ctx._source.search_revision = params.revision;
    changed = true;
}
if (!params.deleted && (ctx._source.owner_version == null
    || ctx._source.owner_version < params.owner_version)) {
    ctx._source.owner_version = params.owner_version;
    ctx._source.owner_is_active = params.owner_active;
    changed = true;
}
if (!changed) { ctx.op = 'none'; }
"""

_APPLY_OWNER = """
if (ctx._source.owner_version == null || ctx._source.owner_version < params.version) {
    ctx._source.owner_version = params.version;
    ctx._source.owner_is_active = params.active;
} else {
    ctx.op = 'noop';
}
"""


class OpenSearchProductSearch:
    """Thin OpenSearch adapter for the public Product read model."""

    def __init__(
        self,
        *,
        base_url: str,
        index_name: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client = client or httpx.AsyncClient(base_url=base_url)
        self._owns_client = client is None
        self._index_name = index_name
        self._index_ready = False
        self._index_ready_lock = asyncio.Lock()
        self._reindex_target: str | None = None
        self._rebuild_alias = f"{index_name}-rebuild-v2"

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def search(
        self,
        query: str | None = None,
        *,
        category: str | None = None,
        min_price: float | None = None,
        max_price: float | None = None,
        sort: ProductSortOption | None = None,
        limit: int = 20,
        cursor: SearchCursor | None = None,
    ) -> Page[ProductView]:
        resolved_sort = resolve_search_sort(query, sort)
        filters: list[dict[str, object]] = [
            {"term": {"is_active": True}},
            {"term": {"owner_is_active": True}},
        ]
        if category is not None:
            filters.append({"term": {"category": category}})
        if min_price is not None or max_price is not None:
            price_range: dict[str, float] = {}
            if min_price is not None:
                price_range["gte"] = min_price
            if max_price is not None:
                price_range["lte"] = max_price
            filters.append({"range": {"price": price_range}})

        bool_query: dict[str, object] = {"filter": filters}
        tenant = get_catalog_tenant()
        if tenant is None:
            bool_query["must_not"] = [{"exists": {"field": "tenant_id"}}]
        else:
            filters.append({"term": {"tenant_id": str(tenant)}})
        if query:
            bool_query["must"] = [
                {
                    "multi_match": {
                        "query": query,
                        "fields": [
                            "name.ru^3",
                            "name.en^3",
                            "description.ru",
                            "description.en",
                        ],
                        "fuzziness": "AUTO",
                    }
                }
            ]

        body: dict[str, object] = {
            "size": limit + 1,
            "query": {"bool": bool_query},
            "sort": _SORT_CLAUSES[resolved_sort],
        }
        if cursor is not None:
            body["search_after"] = [cursor.sort_value, str(cursor.product_id)]

        async with observe_opensearch_latency("search"):
            response = await self._client.post(
                f"/{self._index_name}/_search", json=body
            )
        if response.status_code == 404:
            return Page(
                items=[],
                page_info=PageInfo(
                    next_cursor=None, prev_cursor=None, has_more=False, has_prev=False
                ),
            )
        response.raise_for_status()
        hits = response.json()["hits"]["hits"]
        has_more = len(hits) > limit
        page_hits = hits[:limit]
        items = [self._to_view(hit["_source"]) for hit in page_hits]

        next_cursor = None
        if has_more and page_hits:
            sort_values = page_hits[-1]["sort"]
            next_cursor = encode_search_cursor(
                SearchCursor(
                    sort=resolved_sort,
                    sort_value=float(sort_values[0]),
                    product_id=uuid.UUID(str(sort_values[1])),
                )
            )
        return Page(
            items=items,
            page_info=PageInfo(
                next_cursor=next_cursor,
                prev_cursor=None,
                has_more=has_more,
                has_prev=False,
            ),
        )

    async def index(
        self, snapshot: ProductSearchSnapshot, *, owner_is_active: bool
    ) -> None:
        await self._ensure_index()
        await self._write_snapshot(
            self._index_name, snapshot, owner_is_active=owner_is_active
        )
        # The rebuild alias makes mirroring visible to independently-running
        # worker processes too.  Outside a rebuild it simply resolves to 404.
        await self._write_snapshot(
            self._rebuild_alias,
            snapshot,
            owner_is_active=owner_is_active,
            ignore_missing=True,
        )

    async def index_rebuild(
        self, snapshot: ProductSearchSnapshot, *, owner_is_active: bool
    ) -> None:
        if self._reindex_target is None:
            raise RuntimeError("Search reindex has not been started")
        await self._write_snapshot(
            self._reindex_target, snapshot, owner_is_active=owner_is_active
        )

    async def begin_reindex(self) -> None:
        await self._ensure_index()
        if self._reindex_target is not None:
            raise RuntimeError("Search reindex is already running")
        target = f"{self._index_name}-v{datetime.now(UTC):%Y%m%d%H%M%S%f}"
        response = await self._client.put(
            f"/{target}",
            json={
                "settings": self._index_settings(),
                "mappings": {"properties": self._index_properties()},
            },
        )
        response.raise_for_status()
        mirror_alias_response = await self._client.post(
            "/_aliases",
            json={
                "actions": [{"add": {"index": target, "alias": self._rebuild_alias}}]
            },
        )
        mirror_alias_response.raise_for_status()
        self._reindex_target = target

    async def complete_reindex(self) -> None:
        target = self._reindex_target
        if target is None:
            raise RuntimeError("Search reindex has not been started")
        response = await self._client.post(
            "/_aliases",
            json={
                "actions": [
                    {"remove": {"index": "*", "alias": self._index_name}},
                    {"add": {"index": target, "alias": self._index_name}},
                    {"remove": {"index": target, "alias": self._rebuild_alias}},
                ]
            },
        )
        response.raise_for_status()
        self._reindex_target = None

    async def delete(self, tombstone: ProductSearchTombstone) -> None:
        await self._ensure_index()
        product: dict[str, object] = {
            "id": str(tombstone.product_id),
            "user_id": str(tombstone.user_id),
            "tenant_id": str(tombstone.tenant_id) if tombstone.tenant_id else None,
            "is_active": False,
        }
        for target in (self._index_name, self._rebuild_alias):
            await self._write_product(
                target,
                tombstone.product_id,
                product,
                revision=tombstone.search_revision,
                deleted=True,
                ignore_missing=target == self._rebuild_alias,
            )

    async def set_owner_active(
        self, user_id: uuid.UUID, *, is_active: bool, owner_version: int = 0
    ) -> None:
        query: dict[str, object] = {
            "bool": {
                "should": [
                    {"term": {"user_id": str(user_id)}},
                    {"term": {"user_id.keyword": str(user_id)}},
                ],
                "minimum_should_match": 1,
            }
        }
        for index_name in (self._index_name, self._rebuild_alias):
            refreshed = await self._client.post(f"/{index_name}/_refresh")
            if refreshed.status_code == 404:
                continue
            refreshed.raise_for_status()
            await self._initialize_search_revisions(index_name, query)
            response = await self._client.post(
                f"/{index_name}/_update_by_query",
                params={"conflicts": "proceed", "refresh": "true"},
                json={
                    "query": query,
                    "script": {
                        "source": _APPLY_OWNER,
                        "lang": "painless",
                        "params": {"active": is_active, "version": owner_version},
                    },
                },
            )
            if response.status_code == 404:
                continue
            response.raise_for_status()
            outcome = response.json()
            if (
                outcome.get("timed_out")
                or outcome.get("version_conflicts")
                or outcome.get("failures")
            ):
                raise RuntimeError(
                    "OpenSearch owner projection left unapplied documents"
                )

    async def _initialize_search_revisions(
        self, index: str, query: dict[str, object]
    ) -> None:
        # Use the search hit version before an internal owner update increments it.
        # Bulk updates are fenced by the same hit's sequence and primary term.
        selection = {
            "bool": {
                "filter": [query],
                "must_not": [{"exists": {"field": "search_revision"}}],
            }
        }
        while True:
            response = await self._client.post(
                f"/{index}/_search",
                json={
                    "size": 250,
                    "_source": False,
                    "version": True,
                    "seq_no_primary_term": True,
                    "query": selection,
                },
            )
            if response.status_code == 404:
                return
            response.raise_for_status()
            hits = response.json()["hits"]["hits"]
            if not hits:
                return
            operations: list[dict[str, object]] = []
            for hit in hits:
                operations.extend(
                    (
                        {
                            "update": {
                                "_id": hit["_id"],
                                "if_seq_no": hit["_seq_no"],
                                "if_primary_term": hit["_primary_term"],
                            }
                        },
                        {"doc": {"search_revision": hit["_version"]}},
                    )
                )
            updated = await self._client.post(
                f"/{index}/_bulk",
                params={"refresh": "true"},
                headers={"Content-Type": "application/x-ndjson"},
                content="".join(
                    json.dumps(operation) + "\n" for operation in operations
                ),
            )
            updated.raise_for_status()
            if updated.json()["errors"]:
                raise RuntimeError("OpenSearch legacy revision initialization failed")

    async def _write_snapshot(
        self,
        index_name: str,
        snapshot: ProductSearchSnapshot,
        *,
        owner_is_active: bool,
        ignore_missing: bool = False,
    ) -> None:
        product: dict[str, object] = {
            "id": str(snapshot.product_id),
            "user_id": str(snapshot.user_id),
            "tenant_id": str(snapshot.tenant_id) if snapshot.tenant_id else None,
            "name": snapshot.name,
            "description": snapshot.description,
            "category": snapshot.category,
            "price": snapshot.price,
            "is_active": snapshot.is_active,
            "created_at": snapshot.created_at.isoformat(),
        }
        await self._write_product(
            index_name,
            snapshot.product_id,
            product,
            revision=snapshot.search_revision,
            owner_active=owner_is_active,
            owner_version=snapshot.owner_version,
            ignore_missing=ignore_missing,
        )

    async def _write_product(
        self,
        index_name: str,
        product_id: uuid.UUID,
        product: dict[str, object],
        *,
        revision: int,
        owner_active: bool = False,
        owner_version: int = 0,
        deleted: bool = False,
        ignore_missing: bool = False,
    ) -> None:
        params: dict[str, str | int] = {"retry_on_conflict": 3}
        if ignore_missing:
            params["require_alias"] = "true"
        async with observe_opensearch_latency("delete" if deleted else "index"):
            response = await self._client.post(
                f"/{index_name}/_update/{product_id}",
                params=params,
                json={
                    "scripted_upsert": True,
                    "upsert": {},
                    "script": {
                        "lang": "painless",
                        "source": _APPLY_PRODUCT,
                        "params": {
                            "product": product,
                            "tenant_id": product["tenant_id"],
                            "revision": revision,
                            "owner_active": owner_active,
                            "owner_version": owner_version,
                            "deleted": deleted,
                        },
                    },
                },
            )
        if response.status_code != 404 or not ignore_missing:
            response.raise_for_status()

    async def _ensure_index(self) -> None:
        if self._index_ready:
            return
        async with self._index_ready_lock:
            if self._index_ready:
                return
            concrete_index = f"{self._index_name}-v1"
            response = await self._client.put(
                f"/{concrete_index}",
                json={
                    "settings": self._index_settings(),
                    "mappings": {"properties": self._index_properties()},
                    "aliases": {self._index_name: {}},
                },
            )
            if response.status_code in {200, 201}:
                self._index_ready = True
                return
            if response.status_code != 400:
                response.raise_for_status()
            error = response.json().get("error", {})
            if error.get("type") not in {
                "resource_already_exists_exception",
                "invalid_alias_name_exception",
            }:
                response.raise_for_status()

            # An existing public name can be a legacy concrete index or an
            # alias that already points to a newer generation after a rebuild.
            mapping_response = await self._client.get(f"/{self._index_name}/_mapping")
            if mapping_response.status_code == 404:
                # Recover a v1 index created by the old two-request bootstrap.
                mapping_response = await self._client.get(f"/{concrete_index}/_mapping")
                mapping_response.raise_for_status()
                alias_response = await self._client.put(
                    f"/{concrete_index}/_alias/{self._index_name}"
                )
                alias_response.raise_for_status()
            mapping_response.raise_for_status()
            properties = self._mapping_properties(mapping_response.json())
            rebuild_fields = not self._has_current_mapping(properties)
            mapping = {
                field: definition
                for field, definition in self._index_properties().items()
                if field != "user_id" or field not in properties
            }
            if any(properties.get(field) != value for field, value in mapping.items()):
                update_mapping_response = await self._client.put(
                    f"/{self._index_name}/_mapping",
                    json={"properties": mapping},
                )
                update_mapping_response.raise_for_status()
            if rebuild_fields:
                query: dict[str, object] = {"match_all": {}}
                await self._initialize_search_revisions(self._index_name, query)
                reindex_response = await self._client.post(
                    f"/{self._index_name}/_update_by_query",
                    params={"conflicts": "proceed", "refresh": "true"},
                    json={"query": query},
                )
                reindex_response.raise_for_status()
            self._index_ready = True

    @staticmethod
    def _index_settings() -> dict[str, object]:
        return {
            "number_of_shards": 1,
            "number_of_replicas": 0,
            "analysis": {
                "normalizer": {"lowercase": {"type": "custom", "filter": ["lowercase"]}}
            },
        }

    @staticmethod
    def _multilingual_properties() -> dict[str, object]:
        return {
            field: {
                "type": "text",
                "fields": {
                    "ru": {"type": "text", "analyzer": "russian"},
                    "en": {"type": "text", "analyzer": "english"},
                },
            }
            for field in ("name", "description")
        }

    @staticmethod
    def _index_properties() -> dict[str, object]:
        return {
            **OpenSearchProductSearch._multilingual_properties(),
            "id": {"type": "keyword"},
            "user_id": {"type": "keyword"},
            "search_revision": {"type": "long"},
            "owner_version": {"type": "long"},
            "tenant_id": {"type": "keyword"},
            "category": {"type": "keyword", "normalizer": "lowercase"},
            "price": {"type": "double"},
            "created_at": {"type": "date"},
        }

    def _mapping_properties(self, payload: dict[str, object]) -> dict[str, object]:
        index = payload.get(f"{self._index_name}-v1")
        if not isinstance(index, dict):
            # OpenSearch may return a concrete generation other than v1 when
            # an operator has already rebuilt this alias.
            index = next(
                (value for value in payload.values() if isinstance(value, dict)), None
            )
        if not isinstance(index, dict):
            return {}
        mappings = index.get("mappings")
        if not isinstance(mappings, dict):
            return {}
        properties = mappings.get("properties")
        if not isinstance(properties, dict):
            return {}
        return properties

    def _has_current_mapping(self, properties: dict[str, object]) -> bool:
        return self._has_multilingual_properties(properties) and all(
            properties.get(field) == expected
            for field, expected in (
                ("id", {"type": "keyword"}),
                ("category", {"type": "keyword", "normalizer": "lowercase"}),
                ("price", {"type": "double"}),
                ("created_at", {"type": "date"}),
            )
        )

    @staticmethod
    def _has_multilingual_properties(properties: dict[str, object]) -> bool:
        for field in ("name", "description"):
            definition = properties.get(field)
            if not isinstance(definition, dict):
                return False
            subfields = definition.get("fields")
            if not isinstance(subfields, dict) or not {"ru", "en"} <= subfields.keys():
                return False
        return True

    @staticmethod
    def _to_view(source: dict[str, object]) -> ProductView:
        price = source["price"]
        if isinstance(price, bool) or not isinstance(price, (int, float)):
            raise ValueError("OpenSearch product source has invalid price")
        return ProductView(
            id=uuid.UUID(str(source["id"])),
            name=str(source["name"]),
            description=str(source["description"]),
            price=float(price),
            category=str(source["category"]),
            user_id=uuid.UUID(str(source["user_id"])),
            is_active=bool(source["is_active"]),
        )
