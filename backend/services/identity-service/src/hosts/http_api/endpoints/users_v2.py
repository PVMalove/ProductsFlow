from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.errors import ApiError
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemDetails, ProblemRoute
from kernel_platform.security import Actor
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.user import UserView
from core.application.commands import DeactivateUserCommandHandler
from core.application.commands.deactivate_user import DeactivateUserCommand
from core.application.queries import GetCurrentUserHandler, GetCurrentUserQuery
from core.container import Container
from core.domain.value_objects.user_id import UserId
from infrastructure.db.entity_configurations.models import (
    DeactivationOperationModel,
    ReactivationOperationModel,
)
from infrastructure.db.reactivation import ReactivationOperations

_PROBLEM = {
    "content": {
        ProblemDetails.media_type: {"schema": ProblemDetails.model_json_schema()}
    }
}


class DeactivationStatus(BaseModel):
    operation_id: UUID
    user_id: UUID
    status: Literal["pending", "completed", "superseded"]


class ReactivationStatus(BaseModel):
    operation_id: UUID
    user_id: UUID
    status: Literal["pending", "completed"]
    requested_at: datetime | None = None
    keycloak_enabled_at: datetime | None = None
    keycloak_failure: str | None = None
    completed_at: datetime | None = None


def build_router(
    required: Callable[..., Awaitable[Actor]],
    admin: Callable[..., Awaitable[Actor]],
    keycloak_router: APIRouter,
) -> tuple[APIRouter, APIRouter]:
    router = APIRouter(prefix="/api/v2", route_class=ProblemRoute)
    router.include_router(keycloak_router)
    schema = APIRouter()

    @router.get(
        "/users/me",
        tags=["users"],
        responses={
            401: {"description": "Authentication required", **_PROBLEM},
            403: {"description": "Account disabled", **_PROBLEM},
            404: {"description": "Profile missing", **_PROBLEM},
        },
    )
    @inject
    async def read_profile(
        actor: Annotated[Actor, Depends(required)],
        handler: Annotated[
            GetCurrentUserHandler, Depends(Provide[Container.current_user])
        ],
        response: Response,
    ) -> UserView:
        response.headers["Cache-Control"] = "no-store"
        result = await handler.execute(
            GetCurrentUserQuery(user_id=UserId.create(actor.id))
        )
        return unwrap_result(result)

    @router.patch("/users/{user_id}/deactivate", tags=["users"], status_code=202)
    @inject
    async def start_deactivation(
        user_id: UUID,
        actor: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            DeactivateUserCommandHandler, Depends(Provide[Container.deactivate])
        ],
        response: Response,
        barrier_key_file: Annotated[
            str, Depends(Provide[Container.config.identity_owner_barrier_key_file])
        ],
    ) -> DeactivationStatus:
        if not barrier_key_file:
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

    @router.get(
        "/users/{user_id}/deactivation-operations/{operation_id}", tags=["users"]
    )
    @inject
    async def deactivation_status(
        user_id: UUID,
        operation_id: UUID,
        _actor: Annotated[Actor, Depends(admin)],
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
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
        return DeactivationStatus(
            operation_id=operation_id, user_id=user_id, status=state
        )

    @router.patch("/users/{user_id}/activate", tags=["users"], status_code=202)
    @inject
    async def start_reactivation(
        user_id: UUID,
        actor: Annotated[Actor, Depends(admin)],
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
        response: Response,
    ) -> ReactivationStatus:
        operation_id = unwrap_result(
            await ReactivationOperations(session).request(user_id, actor.id)
        )
        response.headers["Location"] = (
            f"/api/v2/users/{user_id}/reactivation-operations/{operation_id}"
        )
        response.headers["Cache-Control"] = "no-store"
        return ReactivationStatus(
            operation_id=operation_id, user_id=user_id, status="pending"
        )

    @router.get(
        "/users/{user_id}/reactivation-operations/{operation_id}", tags=["users"]
    )
    @inject
    async def reactivation_status(
        user_id: UUID,
        operation_id: UUID,
        _actor: Annotated[Actor, Depends(admin)],
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
        response: Response,
    ) -> ReactivationStatus:
        operation = await session.get(ReactivationOperationModel, operation_id)
        if operation is None or operation.user_id != user_id:
            raise ApiError(
                status_code=404,
                code="reactivation_operation_not_found",
                message="Операция реактивации не найдена",
            )
        response.headers["Cache-Control"] = "no-store"
        return ReactivationStatus(
            operation_id=operation_id,
            user_id=user_id,
            status="completed" if operation.completed_at is not None else "pending",
            requested_at=operation.requested_at,
            keycloak_enabled_at=operation.keycloak_enabled_at,
            keycloak_failure=operation.keycloak_failure,
            completed_at=operation.completed_at,
        )

    @schema.get("/api/v2/identity/openapi.json", include_in_schema=False)
    async def openapi_v2() -> dict[str, Any]:
        return get_openapi(
            title="ProductsFlow Identity API", version="2", routes=router.routes
        )

    return router, schema
