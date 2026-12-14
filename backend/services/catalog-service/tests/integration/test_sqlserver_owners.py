import os
from uuid import uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from core.application.owner_lifecycle import OwnerLifecycleEvent
from infrastructure.settings import Settings
from infrastructure.sqlserver.engine import build_sqlserver_engine
from infrastructure.sqlserver.owners import apply_owner_event
from infrastructure.sqlserver.schema import owners


async def test_migrated_owner_keeps_independent_versions_and_deduplicates() -> None:
    dsn = os.getenv("PRODUCTSFLOW_TEST_CATALOG_SQLSERVER_DSN")
    if not dsn:
        pytest.skip("An isolated, migrated SQL Server Catalog database is required")
    pytest.importorskip("aioodbc")
    options = Settings.model_validate({"catalog_sqlserver_database_url": dsn})
    engine = build_sqlserver_engine(options)
    sessions = async_sessionmaker(engine)
    user_id = uuid4()
    base_version = (user_id.int & ((1 << 61) - 1)) + 1
    try:
        async with sessions() as session:
            await session.execute(
                insert(owners).values(
                    user_id=user_id,
                    role="user",
                    is_active=True,
                    last_applied_outbox_id=base_version,
                )
            )
            change_role = OwnerLifecycleEvent(user_id, base_version + 2, "admin", None)
            deactivate = OwnerLifecycleEvent(user_id, base_version + 1, None, False)
            assert await apply_owner_event(session, change_role, "user.role_changed.v1")
            assert await apply_owner_event(session, deactivate, "user.deactivated.v1")
            assert not await apply_owner_event(
                session, deactivate, "user.deactivated.v1"
            )
            state = (
                (
                    await session.execute(
                        select(owners).where(owners.c.user_id == user_id)
                    )
                )
                .mappings()
                .one()
            )
            assert state["role"] == "admin"
            assert state["is_active"] is False
            assert state["role_version"] == base_version + 2
            assert state["activity_version"] == base_version + 1
            assert state["last_applied_outbox_id"] == base_version + 2
    finally:
        await engine.dispose()
