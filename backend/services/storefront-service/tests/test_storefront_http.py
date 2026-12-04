import uuid
from pathlib import Path

import grpc
import httpx
import pytest
from kernel_platform.grpc_contracts import catalog_read_pb2 as messages
from kernel_platform.grpc_contracts import catalog_read_pb2_grpc as services
from kernel_platform.grpc_contracts.money_pb2 import Money

from hosts.http_api import app


class CatalogRpc:
    def __init__(self) -> None:
        self.product_id = str(uuid.uuid4())
        self.metadata: list[str | bytes] = []

    def summary(self) -> messages.ProductSummary:
        return messages.ProductSummary(
            product_id=self.product_id,
            name="Tea",
            category="Drinks",
            price=Money(amount_minor=125, currency="RUB"),
        )

    async def ListProductCards(self, request, context):
        self.metadata.append(dict(context.invocation_metadata())["authorization"])
        assert request.limit == 1
        assert request.only_in_stock
        return messages.ListProductCardsResponse(
            items=[messages.CatalogItem(product=self.summary(), in_stock=True)],
            next_cursor="cursor",
        )

    async def GetProductCard(self, request, context):
        if request.product_id != self.product_id:
            await context.abort(grpc.StatusCode.NOT_FOUND, "internal details")
        return messages.ProductCard(
            item=messages.CatalogItem(product=self.summary(), in_stock=True),
            description="Green tea",
        )

    async def SearchProducts(self, request, context):
        assert request.query == "tea"
        await context.abort(grpc.StatusCode.DEADLINE_EXCEEDED, "internal deadline")

    async def BatchGetCartProducts(self, request, context):
        raise AssertionError("Unexpected batch call")


async def test_web_and_ios_catalog_share_public_rpc_but_not_client_tokens(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    catalog = CatalogRpc()
    server = grpc.aio.server()
    services.add_CatalogReadServiceServicer_to_server(catalog, server)
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    credential = tmp_path / "token"
    credential.write_text("test-service")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("STOREFRONT_CATALOG_TOKEN_FILE", str(credential))
    monkeypatch.setenv("STOREFRONT_CATALOG_GRPC_TARGET", f"127.0.0.1:{port}")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://storefront"
            ) as client,
        ):
            params = {"limit": "1", "only_in_stock": "true"}
            web = await client.get("/api/web/v1/catalog/products", params=params)
            ios = await client.get(
                "/api/ios/v1/catalog/products",
                params=params,
                headers={"Authorization": "Bearer unrelated-visitor-token"},
            )
            assert web.status_code == ios.status_code == 200
            assert web.json() == ios.json()
            assert "x-request-id" in web.headers
            assert web.json()["meta"]["next_cursor"] == "cursor"
            assert web.json()["data"][0]["price"] == {
                "amount_minor": 125,
                "currency": "RUB",
            }
            assert catalog.metadata == ["Bearer test-service"] * 2

            detail = await client.get(
                f"/api/web/v1/catalog/products/{catalog.product_id}"
            )
            assert detail.json()["data"]["description"] == "Green tea"
            missing = await client.get(f"/api/ios/v1/catalog/products/{uuid.uuid4()}")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "product_not_found"
            deadline = await client.get(
                "/api/web/v1/catalog/search", params={"q": " tea "}
            )
            assert deadline.status_code == 504
            assert deadline.json()["error"]["code"] == "catalog_timeout"
            invalid = await client.get(
                "/api/web/v1/catalog/products", params={"limit": 51}
            )
            assert invalid.status_code == 400
    finally:
        await server.stop(grace=0)
