"""Owner visibility snapshots bound to the SQL Server writer transaction."""

from datetime import UTC, datetime
from uuid import UUID

from observability_core.trace_context import serialize_trace_context
from sqlalchemy import insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.owner_lifecycle import OwnerLifecycleEvent
from core.application.ports import OwnerSnapshot
from infrastructure.sqlserver.schema import owners, processed_messages


def _snapshot(row: RowMapping | None) -> OwnerSnapshot | None:
    if row is None:
        return None
    return OwnerSnapshot(
        row["user_id"],
        row["role"],
        bool(row["is_active"]),
        row["last_applied_outbox_id"],
    )


def _field_version(row: RowMapping, field: str) -> int:
    value = row[field]
    return row["last_applied_outbox_id"] if value is None else value


class SqlServerOwnerReadModel:
    def __init__(self, session: AsyncSession, *, lock_for_write: bool = False) -> None:
        self._session = session
        self._lock_for_write = lock_for_write

    async def get(self, user_id: UUID) -> OwnerSnapshot | None:
        statement = select(owners).where(owners.c.user_id == user_id)
        if self._lock_for_write:
            statement = statement.with_hint(owners, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        return _snapshot(
            (await self._session.execute(statement)).mappings().one_or_none()
        )

    async def find_by_role(self, role: str) -> OwnerSnapshot | None:
        statement = (
            select(owners)
            .where(owners.c.role == role)
            .order_by(owners.c.user_id)
            .limit(1)
        )
        return _snapshot(
            (await self._session.execute(statement)).mappings().one_or_none()
        )

    async def upsert(self, owner: OwnerSnapshot) -> None:
        statement = (
            select(owners.c.last_applied_outbox_id)
            .where(owners.c.user_id == owner.user_id)
            .with_hint(owners, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        )
        applied = await self._session.scalar(statement)
        version = owner.last_applied_outbox_id
        values = {
            "role": owner.role,
            "is_active": owner.is_active,
            "last_applied_outbox_id": version,
            "role_version": version,
            "activity_version": version,
        }
        if applied is None:
            await self._session.execute(
                insert(owners).values(user_id=owner.user_id, **values)
            )
        elif applied < version:
            await self._session.execute(
                update(owners).where(owners.c.user_id == owner.user_id).values(**values)
            )


async def apply_owner_event(
    session: AsyncSession, event: OwnerLifecycleEvent, event_type: str
) -> bool:
    claimed = await session.scalar(
        select(processed_messages.c.message_id)
        .where(processed_messages.c.message_id == event.version)
        .with_hint(processed_messages, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
    )
    if claimed is not None:
        return False
    await session.execute(
        insert(processed_messages).values(
            message_id=event.version,
            event_type=event_type,
            processed_at=datetime.now(UTC),
            trace_context=serialize_trace_context(),
        )
    )
    owner = (
        (
            await session.execute(
                select(owners)
                .where(owners.c.user_id == event.user_id)
                .with_hint(owners, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
            )
        )
        .mappings()
        .one_or_none()
    )
    role_version = event.version if event.role is not None else -1
    activity_version = event.version if event.is_active is not None else -1
    if owner is None:
        await session.execute(
            insert(owners).values(
                user_id=event.user_id,
                role=event.role or "user",
                is_active=event.is_active if event.is_active is not None else False,
                last_applied_outbox_id=event.version,
                role_version=role_version,
                activity_version=activity_version,
            )
        )
    else:
        changes: dict[str, object] = {}
        if event.role is not None and role_version > _field_version(
            owner, "role_version"
        ):
            changes.update(role=event.role, role_version=role_version)
        if event.is_active is not None and activity_version > _field_version(
            owner, "activity_version"
        ):
            changes.update(is_active=event.is_active, activity_version=activity_version)
        if changes:
            # Freeze the effective versions before advancing a legacy row's watermark.
            changes.setdefault("role_version", _field_version(owner, "role_version"))
            changes.setdefault(
                "activity_version", _field_version(owner, "activity_version")
            )
            changes["last_applied_outbox_id"] = max(
                event.version, owner["last_applied_outbox_id"]
            )
            await session.execute(
                update(owners)
                .where(owners.c.user_id == event.user_id)
                .values(**changes)
            )
    return True
