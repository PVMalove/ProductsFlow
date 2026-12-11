import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from dependency_injector import providers
from kernel_domain.result import Result
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.payment import PaymentAuthorizationView
from core.application.queries import LookupPaymentQuery
from core.container import build_container
from hosts.http_api.main import create_app
from settings import settings
from tests.integration.fake_identity_client import FakeIdentityClient


async def test_lookup_requests_share_one_session_and_isolate_app_overrides() -> None:
    started = asyncio.Barrier(3)
    observed: list[AsyncSession] = []
    closed: list[AsyncSession] = []

    def client_for(label: str, amount: int) -> httpx.AsyncClient:
        graph = build_container(settings)
        identity = FakeIdentityClient()
        owner = uuid4()
        identity.register(label, user_id=owner)

        @asynccontextmanager
        async def sessions() -> AsyncIterator[AsyncSession]:
            async with AsyncSession() as session:
                yield session
            closed.append(session)

        class Lookup:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def execute(
                self, query: LookupPaymentQuery
            ) -> Result[PaymentAuthorizationView]:
                repo = await graph.payments.async_()
                assert repo.session is self.session
                assert query.actor.id == owner
                observed.append(self.session)
                await asyncio.wait_for(started.wait(), timeout=5)
                return Result[PaymentAuthorizationView].ok(
                    PaymentAuthorizationView(
                        uuid4(), query.idempotency_key, amount, "success", "authorized"
                    )
                )

        graph.sessionmaker.override(providers.Object(sessions))
        graph.identity.override(providers.Object(identity))
        graph.lookup.override(providers.Factory(Lookup, graph.request_session))
        return httpx.AsyncClient(
            base_url="http://payment",
            transport=httpx.ASGITransport(app=create_app(graph)),
            headers={"Authorization": f"Bearer {label}"},
        )

    path = "/api/v1/payments/lookup/lookup-key"
    async with client_for("first", 100) as first, client_for("second", 200) as second:
        responses = await asyncio.gather(
            first.get(path), first.get(path), second.get(path)
        )
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert [response.json()["data"]["amount"] for response in responses] == [
        100,
        100,
        200,
    ]
    assert len(observed) == len(set(observed)) == 3
    assert len(closed) == 3 and set(closed) == set(observed)
