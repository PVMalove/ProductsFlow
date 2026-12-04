from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from kernel_domain.errors import Error
from kernel_domain.result import Result

from contracts.keycloak_reconciliation import HistoricalReconciliationBatch
from core.domain.unit_of_work import IdentityUnitOfWork


@dataclass(frozen=True)
class EnqueueHistoricalReconciliations:
    actor_id: UUID
    limit: int = 100


class HistoricalReconciliationScheduler(Protocol):
    async def enqueue(self, actor_id: UUID, limit: int) -> list[UUID] | None: ...


class EnqueueHistoricalReconciliationsHandler:
    def __init__(
        self, uow: IdentityUnitOfWork, scheduler: HistoricalReconciliationScheduler
    ) -> None:
        self._uow = uow
        self._scheduler = scheduler

    async def execute(
        self, command: EnqueueHistoricalReconciliations
    ) -> Result[HistoricalReconciliationBatch]:
        if not 1 <= command.limit <= 500:
            return Result.fail(
                Error.validation(
                    "invalid_reconciliation_limit", "Лимит должен быть от 1 до 500"
                )
            )
        async with self._uow:
            ids = await self._scheduler.enqueue(command.actor_id, command.limit)
            if ids is None:
                return Result.fail(
                    Error.forbidden(
                        "identity_admin_required", "Требуется активный администратор"
                    )
                )
            await self._uow.commit()
        return Result.ok(HistoricalReconciliationBatch(len(ids), ids))
