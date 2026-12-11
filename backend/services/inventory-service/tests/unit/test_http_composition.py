import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import httpx
from dependency_injector import providers
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.inventory import StockView
from core.container import build_container
from hosts.http_api.main import create_app
from settings import settings


async def test_stock_requests_use_isolated_sessions_and_overrides() -> None:
    started = asyncio.Barrier(3)
    sessions: list[AsyncSession] = []
    closed: list[AsyncSession] = []

    def client_for(quantity: int) -> httpx.AsyncClient:
        graph = build_container(settings)

        @asynccontextmanager
        async def sessionmaker() -> AsyncIterator[AsyncSession]:
            async with AsyncSession() as session:
                yield session
            closed.append(session)

        class Stock:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def execute(self, product_id: UUID) -> StockView:
                assert await graph.request_session.async_() is self.session
                sessions.append(self.session)
                await asyncio.wait_for(started.wait(), timeout=5)
                return StockView(product_id, quantity, 0, quantity)

        graph.sessionmaker.override(providers.Object(sessionmaker))
        graph.get_stock.override(providers.Factory(Stock, graph.request_session))
        return httpx.AsyncClient(
            base_url="http://inventory",
            transport=httpx.ASGITransport(app=create_app(graph)),
        )

    path = f"/api/v2/inventory/{uuid4()}"
    async with client_for(5) as first, client_for(7) as second:
        responses = await asyncio.gather(
            first.get(path), first.get(path), second.get(path)
        )
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert [response.json()["quantity"] for response in responses] == [5, 5, 7]
    assert len(sessions) == len(set(sessions)) == 3
    assert len(closed) == 3 and set(closed) == set(sessions)


async def test_openapi_route_precedes_the_product_id_route() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://inventory"
    ) as client:
        response = await client.get("/api/v2/inventory/openapi.json")

    assert response.status_code == 200
    assert set(response.json()["paths"]) == {
        "/api/v2/inventory/{product_id}",
        "/api/v2/inventory/{product_id}/adjustments",
    }
