from typing import Protocol
from uuid import UUID

from contracts.keycloak_reconciliation import HistoricalReconciliation


class HistoricalReconciliationReader(Protocol):
    async def get(self, operation_id: UUID) -> HistoricalReconciliation | None: ...
