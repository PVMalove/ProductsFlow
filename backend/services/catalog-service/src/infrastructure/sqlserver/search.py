"""SQL Server search owner projection and authoritative reconciliation reads."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import insert, select, text, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.ports import OwnerSearchState, SearchSnapshotWithOwner
from core.application.search_snapshot import ProductSearchSnapshot
from infrastructure.sqlserver.schema import products, search_owners


async def _lock(session: AsyncSession, user_id: UUID, mode: str) -> None:
    result = await session.scalar(
        text(
            "SET NOCOUNT ON; DECLARE @result int; "
            "EXEC @result = sys.sp_getapplock @Resource=:resource, @LockMode=:mode, "
            "@LockOwner='Transaction', @LockTimeout=5000; SELECT @result"
        ),
        {"resource": f"catalog.search.owner:{user_id}", "mode": mode},
    )
    if result is None or result < 0:
        raise RuntimeError(f"Catalog search owner lock failed ({result})")


async def _read(session: AsyncSession, user_id: UUID) -> OwnerSearchState | None:
    row = (
        (
            await session.execute(
                select(search_owners).where(search_owners.c.user_id == user_id)
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return OwnerSearchState(
        user_id, bool(row["is_active"]), row["last_applied_outbox_id"]
    )


class SqlServerOwnerSearchStateStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def get(self, user_id: UUID) -> OwnerSearchState | None:
        async with self._sessions() as session:
            return await _read(session, user_id)

    @asynccontextmanager
    async def for_indexing(
        self, user_id: UUID
    ) -> AsyncIterator[OwnerSearchState | None]:
        async with self._sessions.begin() as session:
            await _lock(session, user_id, "Shared")
            yield await _read(session, user_id)

    @asynccontextmanager
    async def apply(self, state: OwnerSearchState) -> AsyncIterator[bool]:
        async with self._sessions.begin() as session:
            await _lock(session, state.user_id, "Exclusive")
            previous = await _read(session, state.user_id)
            values = {
                "is_active": state.is_active,
                "last_applied_outbox_id": state.last_applied_outbox_id,
            }
            if previous is None:
                await session.execute(
                    insert(search_owners).values(user_id=state.user_id, **values)
                )
            elif state.last_applied_outbox_id <= previous.last_applied_outbox_id:
                yield False
                return
            else:
                await session.execute(
                    update(search_owners)
                    .where(search_owners.c.user_id == state.user_id)
                    .values(**values)
                )
            yield True


_snapshot_query = select(
    products,
    search_owners.c.is_active.label("owner_is_active"),
    search_owners.c.last_applied_outbox_id.label("owner_version"),
).outerjoin(search_owners, search_owners.c.user_id == products.c.user_id)


def _snapshot(row: RowMapping) -> SearchSnapshotWithOwner:
    return SearchSnapshotWithOwner(
        snapshot=ProductSearchSnapshot(
            product_id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            description=row["description"],
            category=row["category"],
            price=float(row["price"]),
            is_active=bool(row["is_active"]),
            search_revision=row["search_revision"],
            created_at=row["created_at"],
            tenant_id=row["tenant_id"],
            owner_version=row["owner_version"] or 0,
        ),
        owner_is_active=bool(row["owner_is_active"]),
    )


class SqlServerProductSearchSnapshotSource:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def get(self, product_id: UUID) -> SearchSnapshotWithOwner | None:
        async with self._sessions() as session:
            row = (
                (
                    await session.execute(
                        _snapshot_query.where(products.c.id == product_id)
                    )
                )
                .mappings()
                .one_or_none()
            )
            return _snapshot(row) if row is not None else None

    async def stream_batches(
        self, *, batch_size: int
    ) -> AsyncIterator[list[SearchSnapshotWithOwner]]:
        after_id: UUID | None = None
        while True:
            statement = _snapshot_query.order_by(products.c.id).limit(batch_size)
            if after_id is not None:
                statement = statement.where(products.c.id > after_id)
            async with self._sessions() as session:
                rows = (await session.execute(statement)).mappings().all()
            if not rows:
                return
            yield [_snapshot(row) for row in rows]
            after_id = rows[-1]["id"]
