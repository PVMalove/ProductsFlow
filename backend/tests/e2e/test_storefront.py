import httpx
import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_storefront_catalog_is_public_and_consistent_across_channels(
    storefront_client: httpx.AsyncClient,
) -> None:
    web = await storefront_client.get(
        "/api/web/v1/catalog/products", params={"limit": 2}
    )
    ios = await storefront_client.get(
        "/api/ios/v1/catalog/products",
        params={"limit": 2},
        headers={"Authorization": "Bearer unrelated-visitor-token"},
    )
    assert web.status_code == ios.status_code == 200
    assert web.json() == ios.json()
    assert len(web.json()["data"]) == 2
    product = web.json()["data"][0]
    assert product["price"]["currency"] == "RUB"
    assert isinstance(product["in_stock"], bool)

    details = await storefront_client.get(
        f"/api/web/v1/catalog/products/{product['product_id']}"
    )
    assert details.status_code == 200
    assert details.json()["data"]["product_id"] == product["product_id"]
    assert details.json()["data"]["description"]
    search = await storefront_client.get(
        "/api/ios/v1/catalog/search", params={"q": "товар"}
    )
    assert search.status_code == 200
    assert isinstance(search.json()["data"], list)
