import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import pytest
from kernel_platform.pagination import Page, PageInfo

from contracts.product import ProductView
from core.application.queries.search_products import SearchProductsQueryHandler
from core.application.search_cursor import (
    ProductSortOption,
    SearchCursor,
    decode_search_cursor,
    encode_search_cursor,
)
from core.domain.product_image import ProductImage

_PRODUCT = ProductView(
    id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
    name="Cordless drill",
    description="18V brushless drill",
    price=99.0,
    category="Tools",
    user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
    is_active=True,
)


class FakeProductSearch:
    """Records every argument the endpoint forwards to the search port, and
    returns a scripted `Page` so tests can assert the BFF envelope shape."""

    def __init__(self, page: Page[ProductView] | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self._page = page or Page(
            items=[_PRODUCT],
            page_info=PageInfo(
                next_cursor=None, prev_cursor=None, has_more=False, has_prev=False
            ),
        )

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
        self.calls.append(
            {
                "query": query,
                "category": category,
                "min_price": min_price,
                "max_price": max_price,
                "sort": sort,
                "limit": limit,
                "cursor": cursor,
            }
        )
        return self._page


class _NoImagesRepository:
    """Stands in for the image-batch-lookup side of `ProductQueryPort` in
    these tests — they exercise the search-port forwarding contract, not
    image attachment (covered separately by the list endpoint's real-DB
    integration tests and by attach_image_urls's own unit coverage), and
    none of these fixture products ever have an uploaded image anyway."""

    async def get_product_images_by_ids(
        self, product_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, ProductImage]:
        return {}


class _UnusedImageStorage:
    async def build_presigned_url(
        self, bucket_name: str, key: str, expires_in: int = 3600
    ) -> str:
        raise AssertionError(
            "build_presigned_url should not be called — _NoImagesRepository "
            "never returns a matching image"
        )


@contextmanager
def _overridden_search(search: FakeProductSearch) -> Iterator[None]:
    from hosts.http_api.dependencies import get_search_products_handler
    from hosts.http_api.main import app

    app.dependency_overrides[get_search_products_handler] = lambda: (
        SearchProductsQueryHandler(
            search, _NoImagesRepository(), _UnusedImageStorage(), "test-bucket"
        )
    )
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_search_products_handler, None)


async def test_public_search_returns_bff_envelope_with_active_text_matches(
    catalog_client,
) -> None:
    search = FakeProductSearch()
    with _overridden_search(search):
        response = await catalog_client.get(
            "/api/v1/products/search", params={"q": "drill"}
        )

    assert response.status_code == 200
    assert response.json() == {
        "data": [
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "name": "Cordless drill",
                "description": "18V brushless drill",
                "price": 99.0,
                "category": "Tools",
                "user_id": "00000000-0000-0000-0000-000000000002",
                "is_active": True,
                "image_url": None,
            }
        ],
        "meta": {
            "next_cursor": None,
            "prev_cursor": None,
            "has_more": False,
            "has_prev": False,
        },
    }
    assert search.calls == [
        {
            "query": "drill",
            "category": None,
            "min_price": None,
            "max_price": None,
            "sort": ProductSortOption.RELEVANCE,
            "limit": 20,
            "cursor": None,
        }
    ]


async def test_public_catalog_without_text_defaults_to_newest(
    catalog_client,
) -> None:
    search = FakeProductSearch()
    with _overridden_search(search):
        response = await catalog_client.get("/api/v1/products/search")

    assert response.status_code == 200
    assert search.calls[0]["query"] is None
    assert search.calls[0]["sort"] is ProductSortOption.NEWEST


@pytest.mark.parametrize("params", [{"q": "x"}, {"q": "x" * 101}])
async def test_public_search_rejects_out_of_bounds_query_with_bff_error(
    catalog_client, params: dict[str, str]
) -> None:
    with _overridden_search(FakeProductSearch()):
        response = await catalog_client.get("/api/v1/products/search", params=params)

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["message"] == "Некорректные данные запроса"
    assert [detail["field"] for detail in body["error"]["details"]] == ["q"]


async def test_public_search_passes_category_and_inclusive_price_range_filters(
    catalog_client,
) -> None:
    search = FakeProductSearch()
    with _overridden_search(search):
        response = await catalog_client.get(
            "/api/v1/products/search",
            params={
                "q": "drill",
                "category": "Tools",
                "min_price": 10,
                "max_price": 99,
            },
        )

    assert response.status_code == 200
    assert search.calls[0]["category"] == "Tools"
    assert search.calls[0]["min_price"] == 10.0
    assert search.calls[0]["max_price"] == 99.0


@pytest.mark.parametrize("sort", ["relevance", "price_asc", "price_desc", "newest"])
async def test_public_search_passes_each_supported_sort_option(
    catalog_client, sort: str
) -> None:
    search = FakeProductSearch()
    with _overridden_search(search):
        response = await catalog_client.get(
            "/api/v1/products/search", params={"q": "drill", "sort": sort}
        )

    assert response.status_code == 200
    assert search.calls[0]["sort"] == ProductSortOption(sort)


async def test_public_search_combines_category_price_sort_and_cursor_in_one_request(
    catalog_client,
) -> None:
    product_id = uuid.UUID("00000000-0000-0000-0000-000000000077")
    cursor = SearchCursor(
        sort=ProductSortOption.PRICE_DESC, sort_value=42.0, product_id=product_id
    )
    token = encode_search_cursor(cursor)
    search = FakeProductSearch()
    with _overridden_search(search):
        response = await catalog_client.get(
            "/api/v1/products/search",
            params={
                "q": "drill",
                "category": "Tools",
                "min_price": 10,
                "max_price": 99,
                "sort": "price_desc",
                "after": token,
            },
        )

    assert response.status_code == 200
    assert search.calls[0] == {
        "query": "drill",
        "category": "Tools",
        "min_price": 10.0,
        "max_price": 99.0,
        "sort": ProductSortOption.PRICE_DESC,
        "limit": 20,
        "cursor": cursor,
    }


async def test_public_search_rejects_an_unsupported_sort_value(
    catalog_client,
) -> None:
    with _overridden_search(FakeProductSearch()):
        response = await catalog_client.get(
            "/api/v1/products/search", params={"q": "drill", "sort": "cheapest"}
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_public_search_decodes_a_valid_cursor_matching_the_requested_sort(
    catalog_client,
) -> None:
    product_id = uuid.UUID("00000000-0000-0000-0000-000000000042")
    cursor = SearchCursor(
        sort=ProductSortOption.PRICE_ASC, sort_value=42.0, product_id=product_id
    )
    token = encode_search_cursor(cursor)
    search = FakeProductSearch()
    with _overridden_search(search):
        response = await catalog_client.get(
            "/api/v1/products/search",
            params={"q": "drill", "sort": "price_asc", "after": token},
        )

    assert response.status_code == 200
    assert search.calls[0]["cursor"] == cursor


async def test_public_search_rejects_a_cursor_encoded_for_a_different_sort(
    catalog_client,
) -> None:
    token = encode_search_cursor(
        SearchCursor(
            sort=ProductSortOption.PRICE_ASC,
            sort_value=42.0,
            product_id=uuid.uuid4(),
        )
    )
    with _overridden_search(FakeProductSearch()):
        response = await catalog_client.get(
            "/api/v1/products/search",
            params={"q": "drill", "sort": "newest", "after": token},
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PRODUCT_SEARCH_INVALID_CURSOR"


async def test_public_search_rejects_a_malformed_cursor(
    catalog_client,
) -> None:
    with _overridden_search(FakeProductSearch()):
        response = await catalog_client.get(
            "/api/v1/products/search",
            params={"q": "drill", "after": "not-a-valid-cursor"},
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PRODUCT_SEARCH_INVALID_CURSOR"


async def test_public_search_page_transition_exposes_next_cursor_in_meta(
    catalog_client,
) -> None:
    boundary_product_id = uuid.uuid4()
    next_token = encode_search_cursor(
        SearchCursor(
            sort=ProductSortOption.RELEVANCE,
            sort_value=1.5,
            product_id=boundary_product_id,
        )
    )
    first_page = Page(
        items=[_PRODUCT],
        page_info=PageInfo(
            next_cursor=next_token, prev_cursor=None, has_more=True, has_prev=False
        ),
    )
    search = FakeProductSearch(first_page)
    with _overridden_search(search):
        first_response = await catalog_client.get(
            "/api/v1/products/search", params={"q": "drill"}
        )

        assert first_response.status_code == 200
        assert first_response.json()["meta"] == {
            "next_cursor": next_token,
            "prev_cursor": None,
            "has_more": True,
            "has_prev": False,
        }

        second_response = await catalog_client.get(
            "/api/v1/products/search", params={"q": "drill", "after": next_token}
        )

    assert second_response.status_code == 200
    forwarded_cursor = search.calls[-1]["cursor"]
    assert forwarded_cursor == decode_search_cursor(
        next_token, expected_sort=ProductSortOption.RELEVANCE
    )


async def test_public_catalog_page_transition_keeps_newest_default(
    catalog_client,
) -> None:
    next_cursor = SearchCursor(
        sort=ProductSortOption.NEWEST,
        sort_value=1_788_048_000_000.0,
        product_id=uuid.uuid4(),
    )
    next_token = encode_search_cursor(next_cursor)
    search = FakeProductSearch(
        Page(
            items=[_PRODUCT],
            page_info=PageInfo(
                next_cursor=next_token,
                prev_cursor=None,
                has_more=True,
                has_prev=False,
            ),
        )
    )

    with _overridden_search(search):
        first_response = await catalog_client.get("/api/v1/products/search")
        second_response = await catalog_client.get(
            "/api/v1/products/search", params={"after": next_token}
        )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert search.calls[0]["sort"] is ProductSortOption.NEWEST
    assert search.calls[1]["sort"] is ProductSortOption.NEWEST
    assert search.calls[1]["cursor"] == next_cursor
