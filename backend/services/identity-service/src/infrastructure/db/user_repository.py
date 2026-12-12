from kernel_platform.pagination import Cursor, PageInfo, encode_cursor
from persistence_postgres.outbox.drain import drain_events_to_outbox
from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.ports import UserListQueryPort, UserPage, UserReadModel
from core.domain.entities.user import User
from core.domain.repositories import UserRepository as UserRepositoryPort
from core.domain.role import Role
from core.domain.value_objects.email import Email
from core.domain.value_objects.user_id import UserId

# Импорт модуля-слушателя намеренный: он регистрирует ORM-события User при
# каждом использовании репозитория, в том числе из application-кода.
from infrastructure.db import audit as _audit  # noqa: F401
from infrastructure.db.deactivation import supersede_pending
from infrastructure.db.entity_configurations.models import UserModel
from infrastructure.db.historical_reconciliation import finish_historical_reconciliation
from infrastructure.db.keycloak_links import enqueue_keycloak_sync

_UserRows = list[UserModel]


def _hydrate_email(value: str) -> Email:
    """Сохранённый email уже был провалидирован `Email.create()` при записи —
    отказ здесь означает, что сама строка повреждена, а не бизнес-ошибку."""
    result = Email.create(value)
    assert result.is_ok, f"invalid email in users row: {value!r}"
    return result.value


def _to_domain(row: UserModel) -> User:
    return User.reconstitute(
        UserId.create(row.id),
        email=_hydrate_email(row.email),
        password_hash=row.password_hash,
        role=Role(row.role),
        is_active=row.is_active,
        is_deleted=row.is_deleted,
        pending_reactivation_id=row.pending_reactivation_id,
    )


class UserRepository:
    """Async-адаптер — единственная граница, видящая и User, и БД."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def exists_by_email(self, email: Email) -> bool:
        return bool(
            await self.session.scalar(
                select(UserModel.id).where(UserModel.email == email.value)
            )
        )

    async def get_by_email(self, email: Email) -> User | None:
        row = await self.session.scalar(
            select(UserModel).where(UserModel.email == email.value)
        )
        return _to_domain(row) if row is not None else None

    async def get_by_id(self, user_id: UserId) -> User | None:
        row = await self.session.get(
            UserModel, user_id.value, with_for_update=True, populate_existing=True
        )
        return _to_domain(row) if row is not None else None

    async def add(self, user: User) -> None:
        self.session.add(_to_model(user))
        await drain_events_to_outbox(self.session, user)

    async def save(self, user: User, *, keycloak_confirmed: bool = False) -> None:
        row = await self.session.get(UserModel, user.id.value)
        if row is None:
            return
        row.email = user.email.value
        row.password_hash = user.password_hash
        row.role = user.role.value
        state_changed = (row.is_active, row.is_deleted) != (
            user.is_active,
            user.is_deleted,
        )
        row.is_active = user.is_active
        row.is_deleted = user.is_deleted
        row.pending_reactivation_id = user.pending_reactivation_id
        if state_changed:
            if not keycloak_confirmed:
                await enqueue_keycloak_sync(
                    self.session, row.id, enabled=user.is_active and not user.is_deleted
                )
            if user.is_active and not user.is_deleted:
                await finish_historical_reconciliation(
                    self.session, row.id, "superseded"
                )
            if user.is_active or user.is_deleted:
                await supersede_pending(self.session, row.id)
        await drain_events_to_outbox(self.session, user)


def _to_model(user: User) -> UserModel:
    return UserModel(
        id=user.id.value,
        email=user.email.value,
        password_hash=user.password_hash,
        role=user.role.value,
        is_active=user.is_active,
        is_deleted=user.is_deleted,
    )


_user_repository_implementation: type[UserRepositoryPort] = UserRepository


def _to_read_model(row: UserModel) -> UserReadModel:
    return UserReadModel(
        id=UserId.create(row.id),
        email=_hydrate_email(row.email),
        role=Role(row.role),
        is_active=row.is_active,
    )


class SqlUserQueryRepository:
    """SQL-адаптер только для чтения для query-порта identity application."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: UserId) -> UserReadModel | None:
        row = await self.session.get(UserModel, user_id.value)
        return _to_read_model(row) if row is not None else None

    async def list(
        self,
        *,
        limit: int,
        after: Cursor | None = None,
        before: Cursor | None = None,
    ) -> UserPage:
        base_stmt = select(UserModel)
        if before is not None:
            stmt = base_stmt.where(
                tuple_(UserModel.created_at, UserModel.id)
                > (before.created_at, before.id)
            ).order_by(UserModel.created_at.asc(), UserModel.id.asc())
            rows, has_prev = await self._overfetch(stmt, limit)
            rows.reverse()
            has_more = True
        else:
            stmt = base_stmt
            if after is not None:
                stmt = stmt.where(
                    tuple_(UserModel.created_at, UserModel.id)
                    < (after.created_at, after.id)
                )
            stmt = stmt.order_by(UserModel.created_at.desc(), UserModel.id.desc())
            rows, has_more = await self._overfetch(stmt, limit)
            has_prev = after is not None

        if not rows:
            return UserPage(
                items=[],
                page_info=PageInfo(
                    next_cursor=None, prev_cursor=None, has_more=False, has_prev=False
                ),
            )

        return UserPage(
            items=[_to_read_model(row) for row in rows],
            page_info=PageInfo(
                next_cursor=(
                    encode_cursor(rows[-1].created_at, rows[-1].id)
                    if has_more
                    else None
                ),
                prev_cursor=(
                    encode_cursor(rows[0].created_at, rows[0].id) if has_prev else None
                ),
                has_more=has_more,
                has_prev=has_prev,
            ),
        )

    async def _overfetch(
        self, stmt: Select[tuple[UserModel]], limit: int
    ) -> tuple[_UserRows, bool]:
        rows: _UserRows = list(
            (await self.session.scalars(stmt.limit(limit + 1))).all()
        )
        return rows[:limit], len(rows) > limit


_user_list_query_port_implementation: type[UserListQueryPort] = SqlUserQueryRepository
