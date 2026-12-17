import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from dependency_injector import providers
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from core.container import Container, resources
from hosts.http_api.main import create_app
from infrastructure.read_model.models import (
    CardProjectionBase,
    CatalogCardOwnerRow,
    CatalogCardRow,
)
from infrastructure.settings import settings

pytestmark = pytest.mark.asyncio(loop_scope="session")
ROOT = "/api/v1/catalog/cards"


async def test_card_projection_and_tenant_cache(
    catalog_container: Container, db_engine: AsyncEngine
) -> None:
    async with db_engine.begin() as connection:
        await connection.run_sync(CardProjectionBase.metadata.create_all)
    tenant, other, owner = uuid4(), uuid4(), uuid4()
    product, second, hidden = uuid4(), uuid4(), uuid4()
    async with async_sessionmaker(db_engine).begin() as session:
        session.add(
            CatalogCardOwnerRow(
                identity_id=owner,
                identity_role="seller",
                identity_is_active=True,
                role_version=1,
                activity_version=1,
            )
        )
        for item, scope, cents in [
            (product, tenant, "57"),
            (second, tenant, "58"),
            (hidden, other, "59"),
        ]:
            session.add(
                CatalogCardRow(
                    product_id=item,
                    tenant_id=scope,
                    name="Drill",
                    description="Cordless",
                    price=Decimal("9012345678901234." + cents),
                    category="Tools",
                    status="active",
                    created_at_utc=datetime.now(UTC),
                    owner_id=owner,
                    owner_role="user",
                    owner_is_active=False,
                    available_stock=2,
                    total_sold_count=10,
                    image_s3_key="drill.jpg",
                )
            )

    url = db_engine.url.render_as_string(hide_password=False)
    graph = catalog_container
    graph.options.override(
        providers.Object(
            settings.model_copy(update={"catalog_read_model_database_url": url})
        )
    )
    graph.config.catalog_read_model_database_url.override(url)
    graph.config.catalog_tenant_required.override(True)
    transport = httpx.ASGITransport(app=create_app(graph))
    async with (
        resources(graph.card_router),
        httpx.AsyncClient(
            transport=transport,
            base_url="http://catalog",
            headers={"X-Catalog-Tenant": str(tenant)},
        ) as client,
    ):
        params = {"sort": "price_asc", "limit": "1", "only_in_stock": "true"}
        page = await client.get(ROOT, params=params)
        assert page.status_code == 200, page.text
        body = json.loads(page.content, parse_float=Decimal)
        card = body["data"][0]
        assert card["id"] == str(product)
        assert card["price"] == Decimal("9012345678901234.57")
        assert card["is_bestseller"] and card["available_stock"] == 2
        assert card["owner_role"] == "seller" and "drill.jpg" in card["image_url"]
        assert "x-catalog-tenant" in page.headers["vary"].lower()
        following = await client.get(
            ROOT, params={**params, "after": body["meta"]["next_cursor"]}
        )
        assert following.json()["data"][0]["id"] == str(second)
        assert not following.json()["meta"]["has_more"]
        for sort in ("newest", "popular", "price_desc"):
            first_page = await client.get(ROOT, params={**params, "sort": sort})
            first_body = first_page.json()
            last_page = await client.get(
                ROOT,
                params={
                    **params,
                    "sort": sort,
                    "after": first_body["meta"]["next_cursor"],
                },
            )
            assert {first_body["data"][0]["id"], last_page.json()["data"][0]["id"]} == {
                str(product),
                str(second),
            }
            assert last_page.json()["meta"]["next_cursor"] is None
        detail = await client.get(f"{ROOT}/{product}")
        assert detail.status_code == 200
        assert detail.headers["content-type"] == "application/json"
        assert json.loads(detail.content, parse_float=Decimal) == {
            "data": card,
            "meta": {},
        }
        assert set(card) == {
            "id",
            "name",
            "description",
            "price",
            "category",
            "owner_id",
            "owner_role",
            "is_active",
            "available_stock",
            "is_in_stock",
            "total_sold_count",
            "is_bestseller",
            "last_sold_at_utc",
            "created_at_utc",
            "image_url",
        }
        assert card["last_sold_at_utc"] is None
        assert datetime.fromisoformat(card["created_at_utc"]).tzinfo == UTC
        cached = await client.get(
            f"{ROOT}/{product}", headers={"If-None-Match": detail.headers["etag"]}
        )
        assert cached.status_code == 304 and cached.content == b""
        assert (await client.get(f"{ROOT}/{hidden}")).status_code == 404
        assert (await client.get(ROOT, params={"after": "bad"})).status_code == 422
        # Reuse the same statement shape with different tenants and price bounds.
        other_page = await client.get(
            ROOT, params=params, headers={"X-Catalog-Tenant": str(other)}
        )
        assert [item["id"] for item in other_page.json()["data"]] == [str(hidden)]
        for cents, expected in (("57", product), ("58", second)):
            price = "9012345678901234." + cents
            filtered = await client.get(
                ROOT,
                params={
                    **params,
                    "category": "Tools",
                    "min_price": price,
                    "max_price": price,
                },
            )
            assert [item["id"] for item in filtered.json()["data"]] == [str(expected)]
