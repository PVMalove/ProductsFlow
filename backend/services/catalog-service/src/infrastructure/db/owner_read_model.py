import uuid

from persistence_postgres.outbox.models import Base
from sqlalchemy import BigInteger, Boolean, Text, select
from sqlalchemy.dialects.postgresql import UUID, insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from core.application.owner_lifecycle import OwnerLifecycleEvent
from core.application.ports import OwnerReadModel, OwnerSnapshot
from infrastructure.db.processed_messages import ProcessedMessage

# Сентинел синхронного добора (ADR 0011): реальные события несут
# `outbox_messages.id >= 1` (bigserial), поэтому строка с версией 0 всегда
# проигрывает первому же настоящему событию.
COLD_START_SENTINEL_VERSION = 0


class OwnerReadModelRow(Base):
    """Локальная read-модель Владельца в catalog (issue #148 миграция,
    issue #149 — первый писатель/читатель): наполняется событиями
    `user.*.v1` консьюмером (issue #151) и синхронным
    добором на холодном промахе (ADR 0011)."""

    __tablename__ = "owner_read_model"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    role: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean)
    last_applied_outbox_id: Mapped[int] = mapped_column(BigInteger, default=0)


async def get_owner_read_model(
    session: AsyncSession, user_id: uuid.UUID, *, for_write: bool = False
) -> OwnerReadModelRow | None:
    return await session.get(
        OwnerReadModelRow,
        user_id,
        with_for_update={"read": True} if for_write else None,
        populate_existing=for_write,
    )


async def find_owner_read_model_by_role(
    session: AsyncSession, role: str
) -> OwnerReadModelRow | None:
    return await session.scalar(
        select(OwnerReadModelRow).where(OwnerReadModelRow.role == role).limit(1)
    )


async def upsert_owner_read_model(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    role: str | None,
    is_active: bool | None,
    last_applied_outbox_id: int,
    commit: bool = True,
) -> None:
    """Один атомарный upsert, версионированный по `last_applied_outbox_id`
    (ADR 0011) — не read-then-write: конкурентные писатели (событийный
    консьюмер и синхронный добор) не открывают окно гонки между ними."""
    # События активации/деактивации identity несут только изменённое поле.
    # Дефолты делают холодную вставку валидной; conflict-выражения сохраняют
    # другое поле, когда существующая строка владельца получает частичное событие.
    insert_role = role if role is not None else "user"
    insert_is_active = is_active if is_active is not None else True
    stmt = insert(OwnerReadModelRow).values(
        user_id=user_id,
        role=insert_role,
        is_active=insert_is_active,
        last_applied_outbox_id=last_applied_outbox_id,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[OwnerReadModelRow.user_id],
        set_={
            "role": (
                stmt.excluded.role if role is not None else OwnerReadModelRow.role
            ),
            "is_active": (
                stmt.excluded.is_active
                if is_active is not None
                else OwnerReadModelRow.is_active
            ),
            "last_applied_outbox_id": stmt.excluded.last_applied_outbox_id,
        },
        where=(
            OwnerReadModelRow.last_applied_outbox_id
            < stmt.excluded.last_applied_outbox_id
        ),
    )
    await session.execute(stmt)
    if commit:
        await session.commit()


async def project_owner_read_model(
    sessions: async_sessionmaker[AsyncSession], event: OwnerLifecycleEvent
) -> bool:
    async with sessions.begin() as session:
        claimed = await session.scalar(
            insert(ProcessedMessage)
            .values(message_id=event.version)
            .on_conflict_do_nothing()
            .returning(ProcessedMessage.message_id)
        )
        if claimed is None:
            return False
        await upsert_owner_read_model(
            session,
            user_id=event.user_id,
            role=event.role,
            is_active=event.is_active,
            last_applied_outbox_id=event.version,
            commit=False,
        )
    return True


class SqlOwnerReadModel:
    """SQL-адаптер для application-порта read-модели владельца."""

    def __init__(self, session: AsyncSession, *, lock_for_write: bool = False) -> None:
        self._session = session
        self._lock_for_write = lock_for_write

    async def get(self, user_id: uuid.UUID) -> OwnerSnapshot | None:
        row = await get_owner_read_model(
            self._session, user_id, for_write=self._lock_for_write
        )
        if row is None:
            return None
        return OwnerSnapshot(
            user_id=row.user_id,
            role=row.role,
            is_active=row.is_active,
            last_applied_outbox_id=row.last_applied_outbox_id,
        )

    async def upsert(self, owner: OwnerSnapshot) -> None:
        await upsert_owner_read_model(
            self._session,
            user_id=owner.user_id,
            role=owner.role,
            is_active=owner.is_active,
            last_applied_outbox_id=owner.last_applied_outbox_id,
            commit=False,
        )

    async def find_by_role(self, role: str) -> OwnerSnapshot | None:
        row = await find_owner_read_model_by_role(self._session, role)
        if row is None:
            return None
        return OwnerSnapshot(
            user_id=row.user_id,
            role=row.role,
            is_active=row.is_active,
            last_applied_outbox_id=row.last_applied_outbox_id,
        )


_owner_read_model_implementation: type[OwnerReadModel] = SqlOwnerReadModel
