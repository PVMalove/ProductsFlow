from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Response
from kernel_platform.http.errors import ApiError
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemRoute
from kernel_platform.security import Actor

from contracts.keycloak_reconciliation import (
    HistoricalReconciliation,
    HistoricalReconciliationBatch,
)
from core.application.commands.enqueue_historical_reconciliations import (
    EnqueueHistoricalReconciliations,
    EnqueueHistoricalReconciliationsHandler,
)
from core.application.queries.historical_reconciliation import (
    HistoricalReconciliationReader,
)
from core.container import Container


def build_router(admin: Callable[..., Awaitable[Actor]]) -> APIRouter:
    router = APIRouter(
        prefix="/keycloak/reconciliations", tags=["keycloak"], route_class=ProblemRoute
    )

    @router.post("/historical-deactivations", status_code=202)
    @inject
    async def enqueue_historical_deactivations(
        actor: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            EnqueueHistoricalReconciliationsHandler,
            Depends(Provide[Container.enqueue_reconciliations]),
        ],
        response: Response,
        issuer: Annotated[
            str, Depends(Provide[Container.config.identity_profile_keycloak_issuer])
        ],
        admin_client: Annotated[
            str, Depends(Provide[Container.config.identity_keycloak_admin_client])
        ],
        limit: int = 100,
    ) -> HistoricalReconciliationBatch:
        if not (issuer and admin_client):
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
    @inject
    async def read_reconciliation(
        operation_id: UUID,
        _actor: Annotated[Actor, Depends(admin)],
        reader: Annotated[
            HistoricalReconciliationReader, Depends(Provide[Container.reconciliations])
        ],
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

    return router
