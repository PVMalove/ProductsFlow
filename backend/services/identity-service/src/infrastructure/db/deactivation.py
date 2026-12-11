from datetime import UTC, datetime
from uuid import UUID

from kernel_platform.owner_barrier import REQUEST_EVENT, OwnerBarrier
from observability_core.trace_context import serialize_trace_context
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.entity_configurations.models import (
    DeactivationOperationModel,
    KeycloakProfileLinkModel,
)


class DeactivationOperations:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def stage(self, user_id: UUID, operation_id: UUID) -> None:
        outbox = OutboxMessage(
            aggregate_type="User",
            aggregate_id=user_id,
            event_type=REQUEST_EVENT,
            payload={"user_id": str(user_id), "operation_id": str(operation_id)},
            occurred_at=datetime.now(UTC),
            trace_context=serialize_trace_context(),
        )
        self._session.add(outbox)
        await self._session.flush()
        linked = await self._session.get(KeycloakProfileLinkModel, user_id)
        self._session.add(
            DeactivationOperationModel(
                id=operation_id,
                user_id=user_id,
                identity_version=outbox.id,
                keycloak_at=datetime.now(UTC) if linked is None else None,
            )
        )


async def acknowledge_catalog(session: AsyncSession, barrier: OwnerBarrier) -> None:
    await session.execute(
        update(DeactivationOperationModel)
        .where(
            DeactivationOperationModel.id == barrier.operation_id,
            DeactivationOperationModel.user_id == barrier.user_id,
            DeactivationOperationModel.identity_version == barrier.identity_version,
            DeactivationOperationModel.catalog_at.is_(None),
            DeactivationOperationModel.superseded_at.is_(None),
        )
        .values(catalog_at=func.now())
    )


async def acknowledge_keycloak(session: AsyncSession, user_id: UUID) -> None:
    await session.execute(
        update(DeactivationOperationModel)
        .where(
            DeactivationOperationModel.user_id == user_id,
            DeactivationOperationModel.keycloak_at.is_(None),
            DeactivationOperationModel.superseded_at.is_(None),
        )
        .values(keycloak_at=func.now())
    )


async def supersede_pending(session: AsyncSession, user_id: UUID) -> None:
    await session.execute(
        update(DeactivationOperationModel)
        .where(
            DeactivationOperationModel.user_id == user_id,
            DeactivationOperationModel.superseded_at.is_(None),
            or_(
                DeactivationOperationModel.catalog_at.is_(None),
                DeactivationOperationModel.keycloak_at.is_(None),
            ),
        )
        .values(superseded_at=func.now())
    )
