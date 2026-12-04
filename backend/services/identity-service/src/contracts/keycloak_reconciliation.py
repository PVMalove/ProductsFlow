from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

ReconciliationOutcome = Literal["revoked", "superseded"]
ReconciliationStatus = Literal["pending", "retrying", "revoked", "superseded"]


@dataclass(frozen=True)
class HistoricalReconciliationBatch:
    enqueued_count: int
    reconciliation_ids: list[UUID]


@dataclass(frozen=True)
class HistoricalReconciliation:
    id: UUID
    user_id: UUID
    requested_at: datetime
    completed_at: datetime | None
    status: ReconciliationStatus
    last_failure: str | None
