import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from core.application.owner_lifecycle import (
    OwnerLifecycleEvent,
    project_owner_search_state,
)
from core.application.ports import OwnerSearchState, ProductSearchIndexer
from infrastructure.db.search_owner_state import (
    SqlOwnerSearchStateStore,
    get_search_owner_state,
    upsert_search_owner_state,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_get_returns_none_when_row_is_missing(db_session: AsyncSession) -> None:
    assert await get_search_owner_state(db_session, uuid.uuid4()) is None


async def test_upsert_creates_a_row_when_missing(db_session: AsyncSession) -> None:
    user_id = uuid.uuid4()

    applied = await upsert_search_owner_state(
        db_session,
        user_id=user_id,
        is_active=True,
        last_applied_outbox_id=1,
    )

    row = await get_search_owner_state(db_session, user_id)
    assert applied is True
    assert row is not None
    assert row.is_active is True
    assert row.last_applied_outbox_id == 1


async def test_upsert_applies_a_newer_version_over_an_older_one(
    db_session: AsyncSession,
) -> None:
    user_id = uuid.uuid4()
    await upsert_search_owner_state(
        db_session, user_id=user_id, is_active=True, last_applied_outbox_id=1
    )

    applied = await upsert_search_owner_state(
        db_session, user_id=user_id, is_active=False, last_applied_outbox_id=2
    )

    row = await get_search_owner_state(db_session, user_id)
    assert applied is True
    assert row is not None
    assert row.is_active is False
    assert row.last_applied_outbox_id == 2


async def test_upsert_ignores_a_duplicate_of_the_same_version(
    db_session: AsyncSession,
) -> None:
    user_id = uuid.uuid4()
    await upsert_search_owner_state(
        db_session, user_id=user_id, is_active=False, last_applied_outbox_id=5
    )

    applied = await upsert_search_owner_state(
        db_session, user_id=user_id, is_active=True, last_applied_outbox_id=5
    )

    row = await get_search_owner_state(db_session, user_id)
    assert applied is False
    assert row is not None
    assert row.is_active is False
    assert row.last_applied_outbox_id == 5


async def test_upsert_ignores_an_older_version_arriving_after_a_newer_one(
    db_session: AsyncSession,
) -> None:
    user_id = uuid.uuid4()
    await upsert_search_owner_state(
        db_session, user_id=user_id, is_active=False, last_applied_outbox_id=5
    )

    applied = await upsert_search_owner_state(
        db_session, user_id=user_id, is_active=True, last_applied_outbox_id=3
    )

    row = await get_search_owner_state(db_session, user_id)
    assert applied is False
    assert row is not None
    assert row.is_active is False
    assert row.last_applied_outbox_id == 5


async def test_search_state_rolls_back_if_visibility_projection_fails(
    db_engine: AsyncEngine,
) -> None:
    store = SqlOwnerSearchStateStore(async_sessionmaker(db_engine))
    event = OwnerLifecycleEvent(uuid.uuid4(), 1, None, False)
    indexer = AsyncMock(spec=ProductSearchIndexer)
    indexer.set_owner_active.side_effect = RuntimeError("index unavailable")

    with pytest.raises(RuntimeError, match="index unavailable"):
        await project_owner_search_state(event, store, indexer)

    assert await store.get(event.user_id) is None
    indexer.set_owner_active.side_effect = None
    assert await project_owner_search_state(event, store, indexer)
    assert await store.get(event.user_id) == OwnerSearchState(event.user_id, False, 1)


async def test_owner_update_waits_for_already_indexing_product(
    db_engine: AsyncEngine,
) -> None:
    store = SqlOwnerSearchStateStore(async_sessionmaker(db_engine))
    owner = uuid.uuid4()
    indexer = AsyncMock(spec=ProductSearchIndexer)
    event = OwnerLifecycleEvent(owner, 1, None, True)

    async with store.for_indexing(owner) as initial:
        assert initial is None
        activation = asyncio.create_task(
            project_owner_search_state(event, store, indexer)
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(activation), 0.2)
        indexer.set_owner_active.assert_not_awaited()

    assert await asyncio.wait_for(activation, 5)
    async with store.for_indexing(owner) as state:
        assert state == OwnerSearchState(owner, True, 1)
    indexer.set_owner_active.assert_awaited_once_with(
        owner, is_active=True, owner_version=1
    )
