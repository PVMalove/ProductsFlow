from typing import Any

from fastapi import APIRouter, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemDetails, ProblemRoute

from contracts.user import UserView
from core.application.queries import GetCurrentUserQuery
from core.domain.value_objects.user_id import UserId
from hosts.http_api.dependencies import GetCurrentUserDI
from hosts.http_api.security import RequiredActor

router = APIRouter(prefix="/api/v2", route_class=ProblemRoute)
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


@schema.get("/api/v2/identity/openapi.json", include_in_schema=False)
async def openapi_v2() -> dict[str, Any]:
    return get_openapi(
        title="ProductsFlow Identity API", version="2", routes=router.routes
    )
