from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.errors import ApiError
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemDetails, ProblemRoute
from pydantic import BaseModel

from contracts.user import UserView
from core.application.commands.deactivate_user import DeactivateUserCommand
from core.application.queries import GetCurrentUserQuery
from core.domain.value_objects.user_id import UserId
from hosts.http_api.dependencies import DeactivateUserDI, GetCurrentUserDI
from hosts.http_api.endpoints.keycloak_reconciliations import router as keycloak_router
from hosts.http_api.security import AdminActor, RequiredActor
from hosts.http_api.session import DbSessionDI
from infrastructure.db.entity_configurations.models import DeactivationOperationModel
from settings import settings

router = APIRouter(prefix="/api/v2", route_class=ProblemRoute)
router.include_router(keycloak_router)
schema = APIRouter()

_PROBLEM = {
    "content": {
        ProblemDetails.media_type: {"schema": ProblemDetails.model_json_schema()}
    }
}


@router.get(
    "/users/me",
    tags=["users"],
    responses={
        401: {"description": "Authentication required", **_PROBLEM},
        403: {"description": "Account disabled", **_PROBLEM},
        404: {"description": "Profile missing", **_PROBLEM},
    },
)
async def read_profile(
    actor: RequiredActor, handler: GetCurrentUserDI, response: Response
) -> UserView:
    response.headers["Cache-Control"] = "no-store"
    result = await handler.execute(GetCurrentUserQuery(user_id=UserId.create(actor.id)))
    return unwrap_result(result)


class DeactivationStatus(BaseModel):
    operation_id: UUID
    user_id: UUID
    status: Literal["pending", "completed", "superseded"]


@router.patch("/users/{user_id}/deactivate", tags=["users"], status_code=202)
async def start_deactivation(
    user_id: UUID, actor: AdminActor, handler: DeactivateUserDI, response: Response
) -> DeactivationStatus:
    if not settings.identity_owner_barrier_key_file:
        raise ApiError(
            status_code=503,
            code="deactivation_barrier_unavailable",
            message="Барьер деактивации не настроен",
        )
    operation_id = uuid4()
    unwrap_result(
        await handler.execute(
            DeactivateUserCommand(
                target_user_id=UserId.create(user_id),
                actor_user_id=UserId.create(actor.id),
                operation_id=operation_id,
            )
        )
    )
    response.headers["Location"] = (
        f"/api/v2/users/{user_id}/deactivation-operations/{operation_id}"
    )
    response.headers["Cache-Control"] = "no-store"
    return DeactivationStatus(
        operation_id=operation_id, user_id=user_id, status="pending"
    )


@router.get("/users/{user_id}/deactivation-operations/{operation_id}", tags=["users"])
async def deactivation_status(
    user_id: UUID,
    operation_id: UUID,
    _actor: AdminActor,
    session: DbSessionDI,
    response: Response,
) -> DeactivationStatus:
    operation = await session.get(DeactivationOperationModel, operation_id)
    if operation is None or operation.user_id != user_id:
        raise ApiError(
            status_code=404,
            code="deactivation_operation_not_found",
            message="Операция деактивации не найдена",
        )
    state: Literal["pending", "completed", "superseded"] = "pending"
    if operation.superseded_at is not None:
        state = "superseded"
    elif operation.catalog_at is not None and operation.keycloak_at is not None:
        state = "completed"
    response.headers["Cache-Control"] = "no-store"
    return DeactivationStatus(operation_id=operation_id, user_id=user_id, status=state)


@schema.get("/api/v2/identity/openapi.json", include_in_schema=False)
async def openapi_v2() -> dict[str, Any]:
    return get_openapi(
        title="ProductsFlow Identity API", version="2", routes=router.routes
    )
