from unittest.mock import AsyncMock

import httpx
import pytest
from dependency_injector import providers
from pymongo.errors import ConnectionFailure
from sqlalchemy.ext.asyncio import AsyncEngine

from core.container import Container
from infrastructure.mongo.read_model import MongoInventoryReadModel

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_readiness_checks_mongo_only_when_configured(
    inventory_client: httpx.AsyncClient,
    inventory_graph: Container,
    db_engine: AsyncEngine,
) -> None:
    with (
        inventory_graph.engine.override(providers.Object(db_engine)),
        inventory_graph.projection_reader.override(providers.Object(None)),
    ):
        response = await inventory_client.get("/health/ready")
        assert response.status_code == 200
        assert response.text == "Healthy"

    reader = AsyncMock(spec=MongoInventoryReadModel)
    reader.ping.side_effect = ConnectionFailure()
    with (
        inventory_graph.engine.override(providers.Object(db_engine)),
        inventory_graph.projection_reader.override(providers.Object(reader)),
    ):
        response = await inventory_client.get("/health/live")
        assert response.status_code == 200
        assert response.text == "Healthy"
        reader.ping.assert_not_called()

        response = await inventory_client.get("/health/ready")
        assert response.status_code == 503
        assert response.text == "Unhealthy"
        reader.ping.assert_awaited_once()
