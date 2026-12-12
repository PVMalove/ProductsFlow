from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from dependency_injector import providers
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.inventory import ReservationProjectionView, StockProjectionView
from core.container import build_container
from hosts.http_api.main import create_app
from settings import Settings
from tests.integration.fake_identity_client import FakeIdentityClient


class Reader:
    def __init__(self, updated_at: datetime) -> None:
        self.updated_at = updated_at

    async def get_stock(self, product_id: UUID) -> StockProjectionView:
        return StockProjectionView(product_id, 9, 2, 7, 42, self.updated_at)

    async def get_reservation(self, order_id: UUID) -> ReservationProjectionView:
        return ReservationProjectionView(
            order_id, "active", self.updated_at, (), 43, self.updated_at
        )


def _client(updated_at: datetime, *, strict: bool = False) -> httpx.AsyncClient:
    graph = build_container(Settings(inventory_projection_strict_freshness=strict))

    @asynccontextmanager
    async def sessionmaker() -> AsyncIterator[AsyncSession]:
        async with AsyncSession() as session:
            yield session

    identity = FakeIdentityClient()
    identity.register("token", user_id=uuid4())
    graph.sessionmaker.override(providers.Object(sessionmaker))
    graph.identity.override(providers.Object(identity))
    graph.projection_reader.override(providers.Object(Reader(updated_at)))
    return httpx.AsyncClient(
        base_url="http://inventory",
        transport=httpx.ASGITransport(app=create_app(graph)),
    )


async def test_stock_caches_projection_and_reservation_requires_authentication() -> (
    None
):
    product_id, order_id = uuid4(), uuid4()
    async with _client(datetime.now(UTC)) as client:
        stock = await client.get(f"/api/v1/inventory/{product_id}")
        assert stock.status_code == 200
        assert stock.json()["data"]["available"] == 7
        assert stock.headers["X-Inventory-Projection-Version"] == "42"
        cached = await client.get(
            f"/api/v1/inventory/{product_id}",
            headers={"If-None-Match": stock.headers["ETag"]},
        )
        assert cached.status_code == 304
        assert cached.headers["X-Inventory-Projection-Version"] == "42"

        route = f"/api/v1/inventory/reservations/{order_id}"
        assert (await client.get(route)).status_code == 401
        reservation = await client.get(route, headers={"Authorization": "Bearer token"})
        assert reservation.status_code == 200
        assert reservation.json()["data"]["order_id"] == str(order_id)


async def test_strict_freshness_returns_retry_after_for_stale_projection() -> None:
    async with _client(
        datetime.now(UTC) - timedelta(seconds=60), strict=True
    ) as client:
        response = await client.get(f"/api/v1/inventory/{uuid4()}")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "2"
    assert response.json()["error"]["code"] == "inventory_projection_stale"
