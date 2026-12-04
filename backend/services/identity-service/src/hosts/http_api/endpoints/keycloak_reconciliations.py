from uuid import UUID

from fastapi import APIRouter, Response
from kernel_platform.http.errors import ApiError
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemRoute

from contracts.keycloak_reconciliation import (
    HistoricalReconciliation,
    HistoricalReconciliationBatch,
)
from core.application.commands.enqueue_historical_reconciliations import (
    EnqueueHistoricalReconciliations,
)
from hosts.http_api.dependencies import (
    EnqueueHistoricalReconciliationsDI,
    HistoricalReconciliationReaderDI,
)
from hosts.http_api.security import AdminActor
from settings import settings

router = APIRouter(
    prefix="/keycloak/reconciliations", tags=["keycloak"], route_class=ProblemRoute
)


@router.post("/historical-deactivations", status_code=202)
async def enqueue_historical_deactivations(
    actor: AdminActor,
    handler: EnqueueHistoricalReconciliationsDI,
    response: Response,
    limit: int = 100,
) -> HistoricalReconciliationBatch:
    if not (
        settings.identity_profile_keycloak_issuer
        and settings.identity_keycloak_admin_client
    ):
        raise ApiError(
            status_code=503,
            code="keycloak_reconciliation_unavailable",
            message="Сверка Keycloak не настроена",
        )
    response.headers["Cache-Control"] = "no-store"
    return unwrap_result(
        await handler.execute(EnqueueHistoricalReconciliations(actor.id, limit))
    )


@router.get("/{operation_id}")
async def read_reconciliation(
    operation_id: UUID,
    _actor: AdminActor,
    reader: HistoricalReconciliationReaderDI,
    response: Response,
) -> HistoricalReconciliation:
    operation = await reader.get(operation_id)
    if operation is None:
        raise ApiError(
            status_code=404,
            code="reconciliation_not_found",
            message="Сверка Keycloak не найдена",
        )
    response.headers["Cache-Control"] = "no-store"
    return operation
