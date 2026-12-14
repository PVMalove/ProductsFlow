import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from dependency_injector import providers
from kernel_domain.result import Result
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from contracts.product_image import ProductImageMutation, ProductImageView
from core.application.commands.upsert_product_image import UpsertProductImageCommand
from core.application.queries.get_product_image import GetProductImageQuery
from core.container import build_container, resources
from hosts.http_api.main import create_app
from infrastructure.settings import settings
from tests.integration.fake_identity_gateway import FakeIdentityGateway

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_image_request_shares_session_and_app_overrides_are_isolated(
    db_engine: AsyncEngine,
) -> None:
    sessions: list[tuple[str, AsyncSession]] = []
    closed: list[AsyncSession] = []
    mutations_started = asyncio.Event()
    pending_mutations = 0

    def make_app(label: str) -> tuple[httpx.AsyncClient, str]:
        graph = build_container(settings)
        identity = FakeIdentityGateway()
        token = f"owner-{label}"
        identity.register(token, user_id=uuid4())
        graph.identity.override(providers.Object(identity))

        @asynccontextmanager
        async def open_session() -> AsyncIterator[AsyncSession]:
            async with AsyncSession(db_engine) as session:
                yield session
            closed.append(session)

        class Upload:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def execute(
                self, command: UpsertProductImageCommand
            ) -> Result[ProductImageMutation]:
                nonlocal pending_mutations
                sessions.append((f"{label}:write", self.session))
                pending_mutations += 1
                if pending_mutations == 3:
                    mutations_started.set()
                await asyncio.wait_for(mutations_started.wait(), timeout=5)
                return Result[ProductImageMutation].ok(ProductImageMutation(False))

        class Read:
            def __init__(self, session: AsyncSession) -> None:
                self.session = session

            async def execute(
                self, query: GetProductImageQuery
            ) -> Result[ProductImageView]:
                sessions.append((f"{label}:read", self.session))
                return Result[ProductImageView].ok(
                    ProductImageView(f"http://{label}.test/image", datetime.now(UTC))
                )

        graph.sessionmaker.override(providers.Object(open_session))
        graph.upsert_image.override(providers.Factory(Upload, graph.request_session))
        graph.get_image.override(providers.Factory(Read, graph.request_session))
        transport = httpx.ASGITransport(app=create_app(graph))
        return httpx.AsyncClient(transport=transport, base_url="http://catalog"), token

    async def upload(client: httpx.AsyncClient, token: str) -> httpx.Response:
        return await client.post(
            f"/api/v1/products/{uuid4()}/image",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("image.png", b"content", "image/png")},
        )

    left, left_token = make_app("left")
    right, right_token = make_app("right")
    async with left, right:
        responses = await asyncio.gather(
            upload(left, left_token),
            upload(left, left_token),
            upload(right, right_token),
        )
    assert [response.status_code for response in responses] == [201, 201, 201]
    assert [response.json()["data"]["image_url"] for response in responses] == [
        "http://left.test/image",
        "http://left.test/image",
        "http://right.test/image",
    ]
    writes = {
        session: key.removesuffix(":write")
        for key, session in sessions
        if key.endswith(":write")
    }
    reads = {
        session: key.removesuffix(":read")
        for key, session in sessions
        if key.endswith(":read")
    }
    assert len(writes) == 3
    assert writes == reads
    assert len(closed) == 3 and set(closed) == writes.keys()


async def test_http_closes_request_sessions_without_restarting_the_engine(
    db_engine: AsyncEngine,
) -> None:
    lifecycle: list[str] = []
    graph = build_container(settings)

    async def engine_resource() -> AsyncIterator[AsyncEngine]:
        lifecycle.append("start")
        try:
            yield db_engine
        finally:
            lifecycle.append("stop")

    graph.engine.override(providers.Resource(engine_resource))
    transport = httpx.ASGITransport(app=create_app(graph))
    async with (
        resources(graph.engine, graph.sessionmaker),
        httpx.AsyncClient(transport=transport, base_url="http://catalog") as client,
    ):
        for _ in range(2):
            response = await client.get("/api/v1/products")
            assert response.status_code == 200
            assert lifecycle == ["start"]
    assert lifecycle == ["start", "stop"]
