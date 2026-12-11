import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import httpx
from dependency_injector import providers
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.ports import UserProjectionSnapshot
from core.application.queries import ListTicketsQuery
from core.container import build_container
from core.domain.entities.ticket import Ticket
from core.domain.repositories import PageInfo, TicketPage
from hosts.http_api.main import create_app
from infrastructure.settings import settings


async def test_ticket_list_shares_one_session_per_request_and_isolates_apps() -> None:
    active = asyncio.Barrier(3)
    accesses: dict[AsyncSession, list[str]] = {}
    closed: list[AsyncSession] = []

    def client_for(label: str) -> httpx.AsyncClient:
        graph = build_container(settings)
        author = uuid4()

        @asynccontextmanager
        async def sessions() -> AsyncIterator[AsyncSession]:
            async with AsyncSession() as session:
                yield session
            closed.append(session)

        class Projection:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def get(self, user_id: UUID) -> UserProjectionSnapshot:
                assert user_id == author
                accesses[self.session] = [label]
                await asyncio.wait_for(active.wait(), timeout=5)
                return UserProjectionSnapshot(user_id, "user", True, False, 1)

        class TicketList:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def execute(self, query: ListTicketsQuery) -> TicketPage:
                assert query.author_id == author
                accesses[self.session].append(label)
                ticket = Ticket.create(
                    author_id=author, subject=label, first_message="Help"
                ).value
                return TicketPage([ticket], PageInfo(None, None, False, False))

        graph.sessionmaker.override(providers.Object(sessions))
        graph.verify_token.override(providers.Object(lambda _: author))
        graph.projection.override(providers.Factory(Projection, graph.request_session))
        graph.list_tickets.override(
            providers.Factory(TicketList, graph.request_session)
        )
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(graph)),
            base_url="http://support",
            headers={"Authorization": f"Bearer {label}"},
        )

    async with client_for("left") as left, client_for("right") as right:
        responses = await asyncio.gather(
            left.get("/api/v1/tickets"),
            left.get("/api/v1/tickets"),
            right.get("/api/v1/tickets"),
        )
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert [response.json()["data"][0]["subject"] for response in responses] == [
        "left",
        "left",
        "right",
    ]
    assert sorted(accesses.values()) == [
        ["left", "left"],
        ["left", "left"],
        ["right", "right"],
    ]
    assert len(closed) == 3 and set(closed) == accesses.keys()
