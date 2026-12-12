from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from kernel_domain.errors import Error
from kernel_domain.result import Result
from kernel_platform.outbox.settings import compute_backoff
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.selectable import Exists

from core.domain.errors import IdentityErrors
from core.domain.role import Role
from core.domain.value_objects.user_id import UserId
from infrastructure.db.entity_configurations.models import (
    DeactivationOperationModel,
    KeycloakProfileLinkModel,
    KeycloakSyncJobModel,
    ReactivationOperationModel,
)
from infrastructure.db.unit_of_work import SqlIdentityUnitOfWork
from infrastructure.db.user_repository import UserRepository

_LEASE_DURATION = timedelta(minutes=1)


class ReactivationOperations:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def request(self, user_id: UUID, actor_id: UUID) -> Result[UUID]:
        async with SqlIdentityUnitOfWork(self._session) as unit:
            locked = {
                item: await unit.users.get_by_id(UserId.create(item))
                for item in sorted({user_id, actor_id})
            }
            actor = locked[actor_id]
            if actor is None or not actor.is_active or actor.role is not Role.ADMIN:
                return Result[UUID].fail(
                    Error.forbidden(
                        "identity_admin_required", "Требуется активный администратор"
                    )
                )
            user = locked[user_id]
            if user is None:
                return Result[UUID].fail(IdentityErrors.user_not_found())

            deactivation = await self._session.scalar(
                select(_pending_deactivation(user_id))
            )
            if deactivation:
                return Result[UUID].fail(IdentityErrors.deactivation_pending())

            pending = user.pending_reactivation_id
            result = user.request_reactivation()
            if result.is_err or pending is not None:
                return result
            self._session.add(
                ReactivationOperationModel(id=result.value, user_id=user_id)
            )
            await unit.users.save(user)
            await unit.commit()
            return result


def _pending_deactivation(user_id: UUID | InstrumentedAttribute[UUID]) -> Exists:
    return exists().where(
        DeactivationOperationModel.user_id == user_id,
        DeactivationOperationModel.superseded_at.is_(None),
        or_(
            DeactivationOperationModel.catalog_at.is_(None),
            DeactivationOperationModel.keycloak_at.is_(None),
        ),
    )


@dataclass(frozen=True)
class ReactivationJob:
    id: UUID
    user_id: UUID
    lease: UUID
    attempts: int
    issuer: str | None
    subject: UUID | None


async def claim_reactivation(
    sessions: async_sessionmaker[AsyncSession],
) -> ReactivationJob | None:
    operation = ReactivationOperationModel
    legacy_sync = exists().where(
        KeycloakSyncJobModel.user_id == operation.user_id,
        KeycloakSyncJobModel.completed_at.is_(None),
    )
    async with sessions.begin() as session:
        entry = (
            await session.execute(
                select(operation, KeycloakProfileLinkModel)
                .outerjoin(
                    KeycloakProfileLinkModel,
                    KeycloakProfileLinkModel.user_id == operation.user_id,
                )
                .where(
                    operation.completed_at.is_(None),
                    operation.next_attempt_at <= func.now(),
                    ~legacy_sync,
                    ~_pending_deactivation(operation.user_id),
                )
                .order_by(operation.next_attempt_at, operation.id)
                .limit(1)
                .with_for_update(of=operation, skip_locked=True)
            )
        ).one_or_none()
        if entry is None:
            return None
        row, link = entry
        lease = uuid4()
        row.lease_id = lease
        row.attempts = min(row.attempts + 1, 1_000_000)
        row.next_attempt_at = datetime.now(UTC) + _LEASE_DURATION
        return ReactivationJob(
            row.id,
            row.user_id,
            lease,
            row.attempts,
            link.issuer if link is not None else None,
            link.subject if link is not None else None,
        )


async def finish_reactivation(
    sessions: async_sessionmaker[AsyncSession],
    job: ReactivationJob,
    failure: str | None,
) -> None:
    operation = ReactivationOperationModel
    async with sessions.begin() as session:
        valid_lease = (
            operation.id == job.id,
            operation.user_id == job.user_id,
            operation.lease_id == job.lease,
            operation.completed_at.is_(None),
        )
        now = datetime.now(UTC)
        if failure is not None:
            await session.execute(
                update(operation)
                .where(*valid_lease)
                .values(
                    lease_id=None,
                    keycloak_failure=failure,
                    next_attempt_at=now + compute_backoff(job.attempts),
                )
            )
            return

        users = UserRepository(session)
        user = await users.get_by_id(UserId.create(job.user_id))
        if user is None or user.pending_reactivation_id != job.id:
            return
        changed = await session.scalar(
            update(operation)
            .where(*valid_lease)
            .values(
                lease_id=None,
                keycloak_failure=None,
                keycloak_enabled_at=now,
                completed_at=now,
            )
            .returning(operation.id)
        )
        if changed is not None:
            if not user.confirm_reactivation(job.id):
                raise RuntimeError(
                    "The pending Identity reactivation changed while locked"
                )
            await users.save(user, keycloak_confirmed=True)
