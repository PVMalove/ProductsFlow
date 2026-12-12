from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
import pytest_asyncio
from dependency_injector import providers
from persistence_postgres.event_store import event_store_metadata
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from core.container import Container, build_container
from hosts.http_api.main import create_app

# Импорт регистрирует ProductModel/ProductAuditLog на общем Base.metadata
# (тот же Base, что и kernel_platform.OutboxMessage) — сам модуль напрямую
# не используется, только его сторонний эффект на импорте.
from infrastructure import db as _db  # noqa: F401
from infrastructure.db import owner_read_model as _owner_read_model  # noqa: F401
from infrastructure.db import processed_messages as _processed_messages  # noqa: F401
from infrastructure.db import product_sales as _product_sales  # noqa: F401
from infrastructure.db import product_stock as _product_stock  # noqa: F401
from infrastructure.db import search_owner_state as _search_owner_state  # noqa: F401
from infrastructure.db.schema import catalog_metadata
from infrastructure.settings import settings
from tests.integration.fake_identity_gateway import FakeIdentityGateway


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def _schema(db_engine: AsyncEngine) -> AsyncIterator[None]:
    """test_support.postgres не запускает миграции (у каждого сервиса своя
    alembic-история) — здесь создаём схему напрямую из ORM-метаданных, тем
    же приёмом, что уже применяет identity-service (tests/integration/
    test_outbox_publisher.py::_outbox_table)."""
    metadata = catalog_metadata()
    async with db_engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.run_sync(event_store_metadata.create_all)
    try:
        yield
    finally:
        async with db_engine.begin() as connection:
            await connection.run_sync(event_store_metadata.drop_all)
            await connection.run_sync(metadata.drop_all)


@pytest.fixture
def identity_gateway() -> FakeIdentityGateway:
    return FakeIdentityGateway()


class FakeImageStorage:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}
        self.deleted: list[tuple[str, str]] = []

    async def read_object(
        self, bucket_name: str, key: str, *, max_bytes: int
    ) -> bytes | None:
        entry = self.objects.get((bucket_name, key))
        if entry is None:
            return None
        body, _ = entry
        if len(body) > max_bytes:
            raise ValueError("Stored product image exceeds the backup size limit")
        return body

    async def put_object(
        self, bucket_name: str, key: str, body: bytes, content_type: str
    ) -> None:
        self.objects[(bucket_name, key)] = (body, content_type)

    async def delete_object(self, bucket_name: str, key: str) -> None:
        self.deleted.append((bucket_name, key))
        self.objects.pop((bucket_name, key), None)

    async def build_presigned_url(
        self, bucket_name: str, key: str, expires_in: int = 3600
    ) -> str:
        return f"http://storage/{bucket_name}/{key}?X-Amz-Signature=fake"


@pytest.fixture
def image_storage() -> FakeImageStorage:
    return FakeImageStorage()


@pytest.fixture
def catalog_container(
    db_session: AsyncSession,
    identity_gateway: FakeIdentityGateway,
    image_storage: FakeImageStorage,
) -> Container:
    @asynccontextmanager
    async def sessionmaker() -> AsyncIterator[AsyncSession]:
        yield db_session

    container = build_container(settings)
    container.sessionmaker.override(providers.Object(sessionmaker))
    container.identity.override(providers.Object(identity_gateway))
    container.storage.override(providers.Object(image_storage))
    return container


@pytest_asyncio.fixture
async def catalog_client(
    catalog_container: Container,
) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(catalog_container))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://catalog"
    ) as client:
        yield client
