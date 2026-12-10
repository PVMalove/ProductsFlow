from collections.abc import Awaitable, Callable
from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import (
    match_offset_page,
    match_page,
    match_result,
    unwrap_result,
)
from kernel_platform.pagination import Page
from kernel_platform.security import Actor

from contracts.user import UserView
from core.application.commands import (
    ActivateUserCommand,
    ActivateUserCommandHandler,
    ChangePasswordCommand,
    ChangePasswordCommandHandler,
    DeactivateUserCommand,
    DeactivateUserCommandHandler,
    DeleteAccountCommand,
    DeleteAccountCommandHandler,
)
from core.application.ports import UserAuditEntry
from core.application.queries import (
    GetCurrentUserHandler,
    GetCurrentUserQuery,
    GetGlobalAuditQuery,
    GetGlobalAuditQueryHandler,
    GetPersonalAuditQuery,
    GetPersonalAuditQueryHandler,
    ListUsersQuery,
    ListUsersQueryHandler,
)
from core.application.views import user_view
from core.container import Container
from core.domain.value_objects.user_id import UserId
from hosts.http_api.schemas import (
    PasswordChange,
    UserActivateRequest,
    UserDeactivateRequest,
    UserGlobalAuditRequest,
    UserListRequest,
    UserTargetAuditRequest,
)


def build_router(
    required: Callable[..., Awaitable[Actor]], admin: Callable[..., Awaitable[Actor]]
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/users", tags=["users"])

    @router.get("/me", response_model=ApiResponse[UserView])
    @inject
    async def read_current_user(
        actor: Annotated[Actor, Depends(required)],
        handler: Annotated[
            GetCurrentUserHandler, Depends(Provide[Container.current_user])
        ],
    ) -> ApiResponse[UserView]:
        query: GetCurrentUserQuery = GetCurrentUserQuery(
            user_id=UserId.create(actor.id)
        )
        result: Result[UserView] = await handler.execute(query)
        return match_result(result)

    @router.delete("/me", response_model=ApiResponse[None])
    @inject
    async def delete_own_account(
        actor: Annotated[Actor, Depends(required)],
        handler: Annotated[
            DeleteAccountCommandHandler, Depends(Provide[Container.delete_account])
        ],
    ) -> ApiResponse[None]:
        command: DeleteAccountCommand = DeleteAccountCommand(
            user_id=UserId.create(actor.id)
        )
        result: Result[None] = await handler.execute(command)
        return match_result(result)

    @router.patch("/me/password", response_model=ApiResponse[UserView])
    @inject
    async def change_own_password(
        request: PasswordChange,
        actor: Annotated[Actor, Depends(required)],
        handler: Annotated[
            ChangePasswordCommandHandler, Depends(Provide[Container.change_password])
        ],
    ) -> ApiResponse[UserView]:
        command: ChangePasswordCommand = request.to_command(actor=actor)
        result: Result[UserView] = await handler.execute(command)
        return match_result(result)

    @router.get("/me/audit", response_model=ApiResponse[list[UserAuditEntry]])
    @inject
    async def read_own_audit_logs(
        actor: Annotated[Actor, Depends(required)],
        handler: Annotated[
            GetPersonalAuditQueryHandler, Depends(Provide[Container.personal_audit])
        ],
    ) -> ApiResponse[list[UserAuditEntry]]:
        query: GetPersonalAuditQuery = GetPersonalAuditQuery(
            user_id=UserId.create(actor.id)
        )
        result = await handler.execute(query)
        return match_result(result)

    @router.get("/audit", response_model=ApiResponse[list[UserAuditEntry]])
    @inject
    async def list_all_audit_logs(
        request: Annotated[UserGlobalAuditRequest, Depends()],
        _admin: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            GetGlobalAuditQueryHandler, Depends(Provide[Container.global_audit])
        ],
    ) -> ApiResponse[list[UserAuditEntry]]:
        query: GetGlobalAuditQuery = request.to_query()
        result = await handler.execute(query)
        return match_offset_page(result)

    @router.get("/", response_model=ApiResponse[list[UserView]])
    @inject
    async def list_users(
        request: Annotated[UserListRequest, Depends()],
        _admin: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            ListUsersQueryHandler, Depends(Provide[Container.list_users])
        ],
    ) -> ApiResponse[list[UserView]]:
        query: ListUsersQuery = request.to_query()
        page = unwrap_result(await handler.execute(query))
        view_page = Page[UserView](
            items=[user_view(item) for item in page.items],
            page_info=page.page_info,
        )
        return match_page(Result.ok(view_page))

    @router.patch("/{user_id}/activate", response_model=ApiResponse[UserView])
    @inject
    async def activate_user(
        request: Annotated[UserActivateRequest, Depends()],
        _admin: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            ActivateUserCommandHandler, Depends(Provide[Container.activate])
        ],
    ) -> ApiResponse[UserView]:
        command: ActivateUserCommand = request.to_command()
        result: Result[UserView] = await handler.execute(command)
        return match_result(result)

    @router.patch("/{user_id}/deactivate", response_model=ApiResponse[UserView])
    @inject
    async def deactivate_user(
        request: Annotated[UserDeactivateRequest, Depends()],
        admin: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            DeactivateUserCommandHandler, Depends(Provide[Container.deactivate])
        ],
    ) -> ApiResponse[UserView]:
        command: DeactivateUserCommand = request.to_command(actor=admin)
        result: Result[UserView] = await handler.execute(command)
        return match_result(result)

    @router.get("/{user_id}/audit", response_model=ApiResponse[list[UserAuditEntry]])
    @inject
    async def read_user_audit_logs(
        request: Annotated[UserTargetAuditRequest, Depends()],
        _admin: Annotated[Actor, Depends(admin)],
        handler: Annotated[
            GetPersonalAuditQueryHandler, Depends(Provide[Container.personal_audit])
        ],
    ) -> ApiResponse[list[UserAuditEntry]]:
        query: GetPersonalAuditQuery = request.to_query()
        result = await handler.execute(query)
        return match_result(result)

    return router
