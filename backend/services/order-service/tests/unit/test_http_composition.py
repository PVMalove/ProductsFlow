import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from dependency_injector import providers
from kernel_domain.result import Result
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.cart import CartView
from core.application.queries import GetCartQuery
from core.container import build_container
from hosts.http_api.main import create_app
from settings import settings
from tests.integration.fake_identity_client import FakeIdentityClient


async def test_cart_requests_have_isolated_sessions_and_overrides() -> None:
    started = asyncio.Barrier(3)
    observed: list[AsyncSession] = []
    closed: list[AsyncSession] = []

    def client_for(token: str) -> httpx.AsyncClient:
        graph = build_container(settings)
        user_id = uuid4()
        identity = FakeIdentityClient()
        identity.register(token, user_id=user_id)

        @asynccontextmanager
        async def sessionmaker() -> AsyncIterator[AsyncSession]:
            async with AsyncSession() as session:
                yield session
            closed.append(session)

        class GetCart:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def execute(self, query: GetCartQuery) -> Result[CartView]:
                assert query.user_id == user_id
                observed.append(self.session)
                await asyncio.wait_for(started.wait(), timeout=5)
                return Result[CartView].ok(CartView.empty())

        graph.sessionmaker.override(providers.Object(sessionmaker))
        graph.identity.override(providers.Object(identity))
        graph.get_cart.override(providers.Factory(GetCart, graph.request_session))
        return httpx.AsyncClient(
            base_url="http://order",
            transport=httpx.ASGITransport(app=create_app(graph)),
            headers={"Authorization": f"Bearer {token}"},
        )

    async with client_for("first") as first, client_for("second") as second:
        responses = await asyncio.gather(
            first.get("/api/v1/cart"),
            first.get("/api/v1/cart"),
            second.get("/api/v1/cart"),
        )
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert len(observed) == len(set(observed)) == 3
    assert len(closed) == 3 and set(closed) == set(observed)
