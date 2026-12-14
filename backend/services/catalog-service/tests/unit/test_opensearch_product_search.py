import json
import uuid
from datetime import datetime

import httpx
import pytest

from core.application.search_cursor import (
    ProductSortOption,
    SearchCursor,
    decode_search_cursor,
)
from core.application.search_snapshot import (
    ProductSearchSnapshot,
    ProductSearchTombstone,
)
from infrastructure.search.opensearch import OpenSearchProductSearch

_CREATED_AT = datetime(2026, 1, 1, 12, 0, 0)


@pytest.mark.asyncio
async def test_index_submits_independent_product_and_owner_versions() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        if request.url.path == "/catalog-products-v1":
            return httpx.Response(200, json={"acknowledged": True})
        return httpx.Response(201, json={"result": "created"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )
    product_id = uuid.UUID("00000000-0000-0000-0000-000000000001")

    await search.index(
        ProductSearchSnapshot(
            product_id=product_id,
            user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            name="Cordless drill",
            description="18V brushless drill",
            category="Tools",
            price=99.0,
            is_active=True,
            search_revision=3,
            created_at=_CREATED_AT,
            owner_version=23,
        ),
        owner_is_active=True,
    )

    create_index, request, rebuild_request = request_log
    assert create_index.url.path == "/catalog-products-v1"
    assert json.loads(create_index.content)["settings"] == {
        "number_of_shards": 1,
        "number_of_replicas": 0,
        "analysis": {
            "normalizer": {"lowercase": {"type": "custom", "filter": ["lowercase"]}}
        },
    }
    assert json.loads(create_index.content)["aliases"] == {"catalog-products": {}}
    assert request.method == "POST"
    assert request.url.path == f"/catalog-products/_update/{product_id}"
    assert dict(request.url.params) == {"retry_on_conflict": "3"}
    data = json.loads(request.content)
    assert data["scripted_upsert"] is True
    params = data["script"]["params"]
    assert params["revision"] == 3 and params["owner_version"] == 23
    assert params["owner_active"] is True
    assert params["product"] == {
        "id": str(product_id),
        "user_id": "00000000-0000-0000-0000-000000000002",
        "name": "Cordless drill",
        "description": "18V brushless drill",
        "category": "Tools",
        "price": 99.0,
        "is_active": True,
        "tenant_id": None,
        "created_at": _CREATED_AT.isoformat(),
    }
    assert (
        rebuild_request.url.path == f"/catalog-products-rebuild-v2/_update/{product_id}"
    )
    assert rebuild_request.url.params["require_alias"] == "true"
    await client.aclose()


@pytest.mark.asyncio
async def test_delete_writes_a_minimal_versioned_tombstone() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        if request.url.path == "/catalog-products-v1":
            return httpx.Response(200, json={"acknowledged": True})
        if request.url.path.startswith("/catalog-products-rebuild-v2/"):
            return httpx.Response(404)
        return httpx.Response(200, json={"result": "noop"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )
    product_id = uuid.UUID("00000000-0000-0000-0000-000000000001")

    await search.delete(
        ProductSearchTombstone(
            product_id=product_id,
            user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            search_revision=2,
        )
    )

    _, request, rebuild_request = request_log
    assert request.method == "POST"
    assert request.url.path == f"/catalog-products/_update/{product_id}"
    data = json.loads(request.content)["script"]["params"]
    assert data["revision"] == 2 and data["deleted"] is True
    assert data["product"] == {
        "id": str(product_id),
        "user_id": "00000000-0000-0000-0000-000000000002",
        "tenant_id": None,
        "is_active": False,
    }
    assert (
        rebuild_request.url.path == f"/catalog-products-rebuild-v2/_update/{product_id}"
    )
    assert rebuild_request.url.params["require_alias"] == "true"
    await client.aclose()


@pytest.mark.asyncio
async def test_reindex_mirrors_live_writes_then_switches_the_alias_atomically() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        if request.url.path.endswith("/_search"):
            return httpx.Response(200, json={"hits": {"hits": []}})
        return httpx.Response(200, json={"acknowledged": True})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )
    snapshot = ProductSearchSnapshot(
        product_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        name="Cordless drill",
        description="18V brushless drill",
        category="Tools",
        price=99.0,
        is_active=True,
        search_revision=4,
        created_at=_CREATED_AT,
    )

    await search.begin_reindex()
    await search.index(snapshot, owner_is_active=True)
    await search.set_owner_active(snapshot.user_id, is_active=False)
    await search.complete_reindex()

    methods_and_paths = [(request.method, request.url.path) for request in request_log]
    assert methods_and_paths[0] == ("PUT", "/catalog-products-v1")
    assert methods_and_paths[1][0] == "PUT"
    assert methods_and_paths[1][1].startswith("/catalog-products-v")
    rebuild_alias_action = json.loads(request_log[2].content)
    live_write, mirrored_write = request_log[3:5]
    assert live_write.url.path == (
        "/catalog-products/_update/00000000-0000-0000-0000-000000000001"
    )
    assert mirrored_write.url.path.startswith("/catalog-products-rebuild-v2/")
    assert mirrored_write.url.path.endswith(
        "/_update/00000000-0000-0000-0000-000000000001"
    )
    live_refresh, _, live_owner_update, mirrored_refresh, _, mirrored_owner_update = (
        request_log[5:11]
    )
    assert live_refresh.url.path == "/catalog-products/_refresh"
    assert mirrored_refresh.url.path == "/catalog-products-rebuild-v2/_refresh"
    assert live_owner_update.url.path == "/catalog-products/_update_by_query"
    assert mirrored_owner_update.url.path.startswith("/catalog-products-rebuild-v2/")
    assert json.loads(mirrored_owner_update.content)["script"]["params"] == {
        "active": False,
        "version": 0,
    }
    final_switch = json.loads(request_log[-1].content)
    assert final_switch["actions"][0] == {
        "remove": {"index": "*", "alias": "catalog-products"}
    }
    assert final_switch["actions"][1]["add"]["alias"] == "catalog-products"
    assert (
        final_switch["actions"][1]["add"]["index"]
        == (rebuild_alias_action["actions"][0]["add"]["index"])
    )
    await client.aclose()


@pytest.mark.asyncio
async def test_search_configures_multilingual_fields_and_weighted_fuzzy_matching() -> (
    None
):
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        if request.url.path == "/catalog-products-v1":
            return httpx.Response(200, json={"acknowledged": True})
        if request.url.path.endswith("/_search"):
            return httpx.Response(200, json={"hits": {"hits": []}})
        return httpx.Response(201, json={"result": "created"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.index(
        ProductSearchSnapshot(
            product_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            name="Аккумуляторная дрель",
            description="Cordless drill for home repairs",
            category="Tools",
            price=99.0,
            is_active=True,
            search_revision=1,
            created_at=_CREATED_AT,
        ),
        owner_is_active=True,
    )
    await search.search("дрел")

    create_index, _, _, search_request = request_log
    assert json.loads(create_index.content)["mappings"] == {
        "properties": {
            **{
                field: {
                    "type": "text",
                    "fields": {
                        "ru": {"type": "text", "analyzer": "russian"},
                        "en": {"type": "text", "analyzer": "english"},
                    },
                }
                for field in ("name", "description")
            },
            "id": {"type": "keyword"},
            "user_id": {"type": "keyword"},
            "search_revision": {"type": "long"},
            "owner_version": {"type": "long"},
            "tenant_id": {"type": "keyword"},
            "category": {"type": "keyword", "normalizer": "lowercase"},
            "price": {"type": "double"},
            "created_at": {"type": "date"},
        }
    }
    assert json.loads(search_request.content)["query"]["bool"]["must"] == [
        {
            "multi_match": {
                "query": "дрел",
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
    await client.aclose()


@pytest.mark.asyncio
async def test_index_migrates_existing_index_and_reindexes_its_documents() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        if request.url.path.endswith("/_search"):
            return httpx.Response(200, json={"hits": {"hits": []}})
        if request.url.path == "/catalog-products-v1":
            return httpx.Response(
                400,
                json={"error": {"type": "resource_already_exists_exception"}},
            )
        if request.url.path == "/catalog-products/_mapping" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "catalog-products-v1": {
                        "mappings": {"properties": {"name": {"type": "text"}}}
                    }
                },
            )
        if request.url.path == "/catalog-products/_mapping":
            return httpx.Response(200, json={"acknowledged": True})
        if request.url.path == "/catalog-products/_update_by_query":
            return httpx.Response(200, json={"updated": 1})
        return httpx.Response(201, json={"result": "created"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.index(
        ProductSearchSnapshot(
            product_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            name="Cordless drill",
            description="18V brushless drill",
            category="Tools",
            price=99.0,
            is_active=True,
            search_revision=1,
            created_at=_CREATED_AT,
        ),
        owner_is_active=True,
    )

    assert [(request.method, request.url.path) for request in request_log] == [
        ("PUT", "/catalog-products-v1"),
        ("GET", "/catalog-products/_mapping"),
        ("PUT", "/catalog-products/_mapping"),
        ("POST", "/catalog-products/_search"),
        ("POST", "/catalog-products/_update_by_query"),
        ("POST", "/catalog-products/_update/00000000-0000-0000-0000-000000000001"),
        (
            "POST",
            "/catalog-products-rebuild-v2/_update/00000000-0000-0000-0000-000000000001",
        ),
    ]
    migration = json.loads(request_log[4].content)
    assert migration["query"] == {"match_all": {}}
    await client.aclose()


@pytest.mark.asyncio
async def test_recovers_public_alias_before_writing_to_orphaned_v1_index() -> None:
    requests: list[tuple[str, str]] = []
    index_name = "catalog-products"

    async def handler(request: httpx.Request) -> httpx.Response:
        method_and_path = request.method, request.url.path
        requests.append(method_and_path)
        if method_and_path == ("PUT", f"/{index_name}-v1"):
            return httpx.Response(
                400, json={"error": {"type": "resource_already_exists_exception"}}
            )
        if method_and_path == ("GET", f"/{index_name}/_mapping"):
            return httpx.Response(404)
        if method_and_path == ("GET", f"/{index_name}-v1/_mapping"):
            return httpx.Response(
                200,
                json={
                    f"{index_name}-v1": {
                        "mappings": {
                            "properties": OpenSearchProductSearch._index_properties()
                        }
                    }
                },
            )
        return httpx.Response(200)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://opensearch"
    ) as client:
        search = OpenSearchProductSearch(
            base_url="http://opensearch", index_name=index_name, client=client
        )
        product_id = uuid.uuid4()
        await search.index(
            ProductSearchSnapshot(
                product_id=product_id,
                user_id=uuid.uuid4(),
                name="Drill",
                description="Cordless drill",
                category="Tools",
                price=99.0,
                is_active=True,
                search_revision=1,
                created_at=_CREATED_AT,
            ),
            owner_is_active=True,
        )

    assert requests == [
        ("PUT", f"/{index_name}-v1"),
        ("GET", f"/{index_name}/_mapping"),
        ("GET", f"/{index_name}-v1/_mapping"),
        ("PUT", f"/{index_name}-v1/_alias/{index_name}"),
        ("POST", f"/{index_name}/_update/{product_id}"),
        ("POST", f"/{index_name}-rebuild-v2/_update/{product_id}"),
    ]


@pytest.mark.asyncio
async def test_index_checks_an_existing_mapping_only_once_per_worker() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        if request.url.path == "/catalog-products-v1":
            return httpx.Response(
                400,
                json={"error": {"type": "resource_already_exists_exception"}},
            )
        if request.url.path == "/catalog-products/_mapping":
            return httpx.Response(
                200,
                json={
                    "catalog-products-v1": {
                        "mappings": {
                            "properties": (OpenSearchProductSearch._index_properties())
                        }
                    }
                },
            )
        return httpx.Response(201, json={"result": "created"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )
    owner_id = uuid.UUID("00000000-0000-0000-0000-000000000002")

    for product_id in (
        uuid.UUID("00000000-0000-0000-0000-000000000001"),
        uuid.UUID("00000000-0000-0000-0000-000000000003"),
    ):
        await search.index(
            ProductSearchSnapshot(
                product_id=product_id,
                user_id=owner_id,
                name="Cordless drill",
                description="18V brushless drill",
                category="Tools",
                price=99.0,
                is_active=True,
                search_revision=1,
                created_at=_CREATED_AT,
            ),
            owner_is_active=True,
        )

    assert [(request.method, request.url.path) for request in request_log] == [
        ("PUT", "/catalog-products-v1"),
        ("GET", "/catalog-products/_mapping"),
        ("POST", "/catalog-products/_update/00000000-0000-0000-0000-000000000001"),
        (
            "POST",
            "/catalog-products-rebuild-v2/_update/00000000-0000-0000-0000-000000000001",
        ),
        ("POST", "/catalog-products/_update/00000000-0000-0000-0000-000000000003"),
        (
            "POST",
            "/catalog-products-rebuild-v2/_update/00000000-0000-0000-0000-000000000003",
        ),
    ]
    await client.aclose()


@pytest.mark.asyncio
async def test_search_filters_by_active_product_and_active_owner() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        return httpx.Response(200, json={"hits": {"hits": []}})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.search("drill")

    [request] = request_log
    body = json.loads(request.content)
    assert body["query"]["bool"]["filter"] == [
        {"term": {"is_active": True}},
        {"term": {"owner_is_active": True}},
    ]
    await client.aclose()


@pytest.mark.asyncio
async def test_search_returns_no_matches_before_the_index_exists() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(404)),
        base_url="http://opensearch",
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    page = await search.search("drill")
    assert page.items == []
    assert page.page_info.has_more is False
    assert page.page_info.next_cursor is None
    await client.aclose()


@pytest.mark.asyncio
async def test_set_owner_active_updates_every_indexed_product_of_the_owner() -> None:
    user_id = uuid.UUID("00000000-0000-0000-0000-000000000002")
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        if request.url.path.endswith("/_search"):
            hits = []
            if len(request_log) == 2:
                hits = [
                    {"_id": "legacy", "_version": 6, "_seq_no": 3, "_primary_term": 1}
                ]
            return httpx.Response(200, json={"hits": {"hits": hits}})
        if request.url.path.endswith("/_bulk"):
            return httpx.Response(200, json={"errors": False})
        return httpx.Response(200, json={"updated": 3})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.set_owner_active(user_id, is_active=False, owner_version=24)

    (refresh, initialize, bulk, _, request, rebuild_refresh, _, rebuild_request) = (
        request_log
    )
    assert [json.loads(line) for line in bulk.content.splitlines()] == [
        {"update": {"_id": "legacy", "if_seq_no": 3, "if_primary_term": 1}},
        {"doc": {"search_revision": 6}},
    ]
    assert refresh.url.path == "/catalog-products/_refresh"
    assert rebuild_refresh.url.path == "/catalog-products-rebuild-v2/_refresh"
    assert request.method == "POST"
    assert request.url.path == "/catalog-products/_update_by_query"
    body = json.loads(request.content)
    assert body["query"] == {
        "bool": {
            "should": [
                {"term": {"user_id": str(user_id)}},
                {"term": {"user_id.keyword": str(user_id)}},
            ],
            "minimum_should_match": 1,
        }
    }
    assert body["script"]["params"] == {"active": False, "version": 24}
    assert request.url.params["refresh"] == "true"
    assert json.loads(initialize.content)["version"] is True
    assert rebuild_request.url.path == "/catalog-products-rebuild-v2/_update_by_query"
    await client.aclose()


@pytest.mark.asyncio
async def test_set_owner_active_is_a_noop_before_the_index_exists() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(404)),
        base_url="http://opensearch",
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.set_owner_active(uuid.uuid4(), is_active=True)
    await client.aclose()


@pytest.mark.asyncio
async def test_search_filters_by_category_and_inclusive_price_range() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        return httpx.Response(200, json={"hits": {"hits": []}})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.search("drill", category="Tools", min_price=10.0, max_price=99.0)

    [request] = request_log
    body = json.loads(request.content)
    assert body["query"]["bool"]["filter"] == [
        {"term": {"is_active": True}},
        {"term": {"owner_is_active": True}},
        {"term": {"category": "Tools"}},
        {"range": {"price": {"gte": 10.0, "lte": 99.0}}},
    ]
    await client.aclose()


@pytest.mark.parametrize(
    ("min_price", "max_price", "expected_range"),
    [
        (10.0, None, {"gte": 10.0}),
        (None, 99.0, {"lte": 99.0}),
    ],
)
@pytest.mark.asyncio
async def test_search_price_range_filter_supports_an_open_ended_bound(
    min_price: float | None,
    max_price: float | None,
    expected_range: dict[str, float],
) -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        return httpx.Response(200, json={"hits": {"hits": []}})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.search("drill", min_price=min_price, max_price=max_price)

    [request] = request_log
    assert json.loads(request.content)["query"]["bool"]["filter"] == [
        {"term": {"is_active": True}},
        {"term": {"owner_is_active": True}},
        {"range": {"price": expected_range}},
    ]
    await client.aclose()


@pytest.mark.parametrize(
    ("sort", "expected_clause"),
    [
        (ProductSortOption.RELEVANCE, [{"_score": "desc"}, {"id": "asc"}]),
        (ProductSortOption.PRICE_ASC, [{"price": "asc"}, {"id": "asc"}]),
        (ProductSortOption.PRICE_DESC, [{"price": "desc"}, {"id": "asc"}]),
        (ProductSortOption.NEWEST, [{"created_at": "desc"}, {"id": "asc"}]),
    ],
)
@pytest.mark.asyncio
async def test_search_sort_clause_ends_with_product_id_tie_breaker(
    sort: ProductSortOption, expected_clause: list[dict[str, str]]
) -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        return httpx.Response(200, json={"hits": {"hits": []}})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.search("drill", sort=sort)

    [request] = request_log
    assert json.loads(request.content)["sort"] == expected_clause
    await client.aclose()


@pytest.mark.asyncio
async def test_catalog_without_text_uses_newest_sort_by_default() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        return httpx.Response(200, json={"hits": {"hits": []}})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.search()

    [request] = request_log
    body = json.loads(request.content)
    assert body["query"]["bool"].get("must") is None
    assert body["sort"] == [{"created_at": "desc"}, {"id": "asc"}]
    await client.aclose()


@pytest.mark.asyncio
async def test_text_search_uses_relevance_sort_by_default() -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        return httpx.Response(200, json={"hits": {"hits": []}})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    await search.search("drill")

    [request] = request_log
    assert json.loads(request.content)["sort"] == [
        {"_score": "desc"},
        {"id": "asc"},
    ]
    await client.aclose()


@pytest.mark.parametrize(
    "sort",
    [
        ProductSortOption.RELEVANCE,
        ProductSortOption.PRICE_ASC,
        ProductSortOption.PRICE_DESC,
        ProductSortOption.NEWEST,
    ],
)
@pytest.mark.asyncio
async def test_search_forwards_cursor_as_opensearch_search_after(
    sort: ProductSortOption,
) -> None:
    request_log: list[httpx.Request] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_log.append(request)
        return httpx.Response(200, json={"hits": {"hits": []}})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )
    product_id = uuid.UUID("00000000-0000-0000-0000-000000000009")

    await search.search(
        "drill",
        sort=sort,
        cursor=SearchCursor(sort=sort, sort_value=42.5, product_id=product_id),
    )

    [request] = request_log
    assert json.loads(request.content)["search_after"] == [42.5, str(product_id)]
    await client.aclose()


@pytest.mark.parametrize(
    "sort",
    [
        ProductSortOption.RELEVANCE,
        ProductSortOption.PRICE_ASC,
        ProductSortOption.PRICE_DESC,
        ProductSortOption.NEWEST,
    ],
)
@pytest.mark.asyncio
async def test_search_builds_next_cursor_from_the_last_hit_when_more_remain(
    sort: ProductSortOption,
) -> None:
    product_ids = [f"00000000-0000-0000-0000-{index:012d}" for index in range(1, 4)]

    async def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "hits": {
                    "hits": [
                        {
                            "sort": [10.0 + index, product_id],
                            "_source": {
                                "id": product_id,
                                "user_id": "00000000-0000-0000-0000-000000000099",
                                "name": "Cordless drill",
                                "description": "18V brushless drill",
                                "category": "Tools",
                                "price": 10.0 + index,
                                "is_active": True,
                            },
                        }
                        for index, product_id in enumerate(product_ids)
                    ]
                }
            },
        )

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://opensearch"
    )
    search = OpenSearchProductSearch(
        base_url="http://opensearch", index_name="catalog-products", client=client
    )

    page = await search.search("drill", sort=sort, limit=2)

    assert [item.id for item in page.items] == [
        uuid.UUID(product_ids[0]),
        uuid.UUID(product_ids[1]),
    ]
    assert page.page_info.has_more is True
    assert page.page_info.next_cursor is not None
    cursor = decode_search_cursor(page.page_info.next_cursor, expected_sort=sort)
    assert cursor.sort_value == 11.0
    assert cursor.product_id == uuid.UUID(product_ids[1])
    await client.aclose()
