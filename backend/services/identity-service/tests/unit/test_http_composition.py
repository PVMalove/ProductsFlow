import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from dependency_injector import providers
from sqlalchemy.ext.asyncio import AsyncSession

from core.container import build_container
from core.domain.entities.user import User
from core.domain.role import Role
from core.domain.value_objects.email import Email
from core.domain.value_objects.user_id import UserId
from hosts.http_api.main import create_app
from settings import settings


async def test_user_lookup_shares_one_session_per_request_and_isolates_apps() -> None:
    active = asyncio.Barrier(3)
    accesses: dict[AsyncSession, list[str]] = {}
    closed: list[AsyncSession] = []

    def client_for(label: str) -> httpx.AsyncClient:
        graph = build_container(settings)
        user_id = UserId.new_id()
        email = Email.create(f"{label}@example.com").value

        @asynccontextmanager
        async def sessions() -> AsyncIterator[AsyncSession]:
            async with AsyncSession() as session:
                yield session
            closed.append(session)

        class Verifier:
            async def verify_token(self, token: str) -> dict[str, str]:
                assert token == label
                return {"sub": str(user_id.value)}

        class Users:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def get_by_id(self, supplied: UserId) -> User:
                assert supplied == user_id
                seen = accesses.setdefault(self.session, [])
                seen.append(label)
                if len(seen) == 1:
                    await asyncio.wait_for(active.wait(), timeout=5)
                return User.reconstitute(
                    supplied,
                    email=email,
                    password_hash="fixture",
                    role=Role.USER,
                    is_active=True,
                )

        graph.sessionmaker.override(providers.Object(sessions))
        graph.token_verifier.override(providers.Object(Verifier()))
        graph.users.override(providers.Factory(Users, graph.request_session))
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(graph)),
            base_url="http://identity",
            headers={"Authorization": f"Bearer {label}"},
        )

    async with client_for("left") as left, client_for("right") as right:
        responses = await asyncio.gather(
            left.get("/api/v1/users/me"),
            left.get("/api/v1/users/me"),
            right.get("/api/v1/users/me"),
        )
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert [response.json()["data"]["email"] for response in responses] == [
        "left@example.com",
        "left@example.com",
        "right@example.com",
    ]
    assert sorted(accesses.values()) == [
        ["left", "left"],
        ["left", "left"],
        ["right", "right"],
    ]
    assert len(closed) == 3 and set(closed) == accesses.keys()
