from uuid import UUID, uuid4

from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.keycloak_reconciliation import (
    HistoricalReconciliation,
    ReconciliationOutcome,
)
from core.application.ports import UserAuditAction
from infrastructure.db.audit import UserAuditLog
from infrastructure.db.entity_configurations.models import (
    HistoricalReconciliationModel,
    KeycloakProfileLinkModel,
    KeycloakSyncJobModel,
    UserModel,
)
from infrastructure.db.keycloak_links import enqueue_keycloak_sync


class SqlHistoricalReconciliations:
    def __init__(self, session: AsyncSession, issuer: str) -> None:
        self._session = session
        self._issuer = issuer

    async def enqueue(self, actor_id: UUID, limit: int) -> list[UUID] | None:
        admin = await self._session.scalar(
            select(UserModel.id)
            .where(
                UserModel.id == actor_id,
                UserModel.role == "admin",
                UserModel.is_active.is_(True),
                UserModel.is_deleted.is_(False),
            )
            .with_for_update(read=True)
        )
        if admin is None:
            return None

        users = await self._session.scalars(
            select(UserModel.id)
            .join(KeycloakProfileLinkModel)
            .outerjoin(
                KeycloakSyncJobModel, KeycloakSyncJobModel.user_id == UserModel.id
            )
            .where(
                KeycloakProfileLinkModel.issuer == self._issuer,
                UserModel.pending_reactivation_id.is_(None),
                or_(UserModel.is_active.is_(False), UserModel.is_deleted.is_(True)),
                or_(
                    KeycloakSyncJobModel.user_id.is_(None),
                    KeycloakSyncJobModel.completed_at.is_not(None)
                    & KeycloakSyncJobModel.desired_enabled.is_(True),
                ),
            )
            .order_by(UserModel.updated_at, UserModel.id)
            .limit(limit)
            .with_for_update(of=UserModel, skip_locked=True)
        )
        requests = []
        for user_id in users:
            if not await enqueue_keycloak_sync(
                self._session, user_id, enabled=False, only_if_historical=True
            ):
                continue
            operation_id = uuid4()
            requests.append((operation_id, user_id))
            self._session.add(
                HistoricalReconciliationModel(id=operation_id, user_id=user_id)
            )
        if requests:
            await self._session.execute(
                insert(UserAuditLog),
                [
                    {
                        "user_id": user_id,
                        "actor_user_id": actor_id,
                        "action": UserAuditAction.KEYCLOAK_RECONCILIATION_REQUESTED,
                        "description": f"Запрошена сверка Keycloak {operation_id}",
                    }
                    for operation_id, user_id in requests
                ],
            )
        return [operation_id for operation_id, _ in requests]

    async def get(self, operation_id: UUID) -> HistoricalReconciliation | None:
        entry = (
            await self._session.execute(
                select(HistoricalReconciliationModel, KeycloakSyncJobModel.last_failure)
                .outerjoin(
                    KeycloakSyncJobModel,
                    KeycloakSyncJobModel.user_id
                    == HistoricalReconciliationModel.user_id,
                )
                .where(HistoricalReconciliationModel.id == operation_id)
            )
        ).one_or_none()
        if entry is None:
            return None
        operation, failure = entry
        return HistoricalReconciliation(
            id=operation.id,
            user_id=operation.user_id,
            requested_at=operation.requested_at,
            completed_at=operation.completed_at,
            status=operation.outcome or ("retrying" if failure else "pending"),
            last_failure=failure if operation.outcome is None else None,
        )


async def finish_historical_reconciliation(
    session: AsyncSession, user_id: UUID, outcome: ReconciliationOutcome
) -> None:
    await session.execute(
        update(HistoricalReconciliationModel)
        .where(
            HistoricalReconciliationModel.user_id == user_id,
            HistoricalReconciliationModel.completed_at.is_(None),
        )
        .values(completed_at=func.statement_timestamp(), outcome=outcome)
    )
