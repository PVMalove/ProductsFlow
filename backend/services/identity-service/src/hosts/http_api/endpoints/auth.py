from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_created

from contracts.user import UserView
from core.application.commands import (
    LoginCommand,
    LoginCommandHandler,
    RegisterUserCommand,
    RegisterUserCommandHandler,
)
from core.container import Container
from core.domain.entities.user import User
from hosts.http_api.errors import raise_command_error
from hosts.http_api.schemas import TokenResponse, UserCreate


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

    @router.post(
        "/register",
        response_model=ApiResponse[UserView],
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def register_user(
        request: UserCreate,
        handler: Annotated[
            RegisterUserCommandHandler, Depends(Provide[Container.register])
        ],
    ) -> ApiResponse[UserView]:
        command: RegisterUserCommand = request.to_command()
        result: Result[UserView] = await handler.execute(command)
        return match_created(result)

    @router.post("/login", response_model=TokenResponse)
    @inject
    async def login_for_access_token(
        form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
        handler: Annotated[LoginCommandHandler, Depends(Provide[Container.login])],
        sign: Annotated[
            Callable[[UUID], str], Depends(Provide[Container.token_signer])
        ],
    ) -> TokenResponse:
        """Логин через OAuth2 password-grant остаётся плоским протокольным
        эндпоинтом для `OAuth2PasswordBearer`/Swagger UI (ADR 0002) — не
        мигрирован на BFF-конверт."""
        command: LoginCommand = LoginCommand(
            email=form_data.username, password=form_data.password
        )
        result: Result[User] = await handler.execute(command)
        if result.is_err:
            raise_command_error(result)
        return TokenResponse(access_token=sign(result.value.id.value))

    return router
