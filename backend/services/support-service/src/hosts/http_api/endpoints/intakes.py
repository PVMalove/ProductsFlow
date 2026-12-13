from collections.abc import Callable
from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Header, Request, Response
from kernel_domain.errors import Error, ErrorType
from kernel_domain.result import Result
from kernel_platform.http.errors import ApiError, status_code_for_error_type
from kernel_platform.security import Actor
from pydantic import BaseModel, Field

from contracts.intake import IntakeView
from core.application.commands.accept_intake import (
    AcceptSupportIntakeCommand,
    AcceptSupportIntakeCommandHandler,
    validate_intake_identity,
)
from core.application.ports import UserProjectionPort
from core.application.queries.get_intake import (
    GetSupportIntakeQuery,
    GetSupportIntakeQueryHandler,
)
from core.container import Container
from hosts.http_api.auth import resolve_actor
from hosts.http_api.problem_route import SupportProblemRoute
from hosts.http_api.support_credentials import (
    credentials,
    same_origin,
    same_origin_read,
    verified_subject,
)
from infrastructure.audio.storage import MAX_AUDIO_BYTES, AudioStorage


class TextInput(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)


def _api_error(error: Error) -> ApiError:
    status = (
        503
        if error.type is ErrorType.FAILURE
        else status_code_for_error_type(error.type)
    )
    return ApiError(status_code=status, code=error.code, message=error.description)


def _intake_view(result: Result[IntakeView]) -> IntakeView:
    if result.is_err:
        raise _api_error(result.error)
    return result.value


def _accepted(request: Request, response: Response, view: IntakeView) -> IntakeView:
    parent = request.url.path.rsplit("/", 1)[0]
    response.headers["Location"] = f"{parent}/{view.id}"
    response.headers["Cache-Control"] = "no-store"
    return view


def build_router() -> tuple[APIRouter, APIRouter, Callable[..., object]]:
    router = APIRouter(prefix="/api/v1/support/intakes")
    router_v2 = APIRouter(
        prefix="/api/v2/support/intakes",
        tags=["intakes"],
        route_class=SupportProblemRoute,
    )
    IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]

    @inject
    async def intake_actor(
        request: Request,
        projection: Annotated[
            UserProjectionPort, Depends(Provide[Container.projection])
        ],
        verify: Annotated[
            Callable[..., UUID], Depends(Provide[Container.verify_token])
        ],
        origin: Annotated[
            str, Depends(Provide[Container.config.support_public_origin])
        ],
    ) -> Actor:
        if "authorization" not in request.headers:
            valid_origin = (
                same_origin_read(request, origin)
                if request.method == "GET"
                else same_origin(request, origin)
            )
            if not valid_origin:
                raise ApiError(
                    status_code=403,
                    code="forbidden",
                    message="Недопустимый источник запроса",
                )
        subject = verified_subject(credentials(request), verify)
        if subject is None:
            raise ApiError(
                status_code=401, code="unauthenticated", message="Требуется авторизация"
            )
        return await resolve_actor(subject, projection)

    @router.post("/text", status_code=202)
    @router_v2.post("/text", status_code=202)
    @inject
    async def text_intake(
        payload: TextInput,
        idempotency_key: IdempotencyKey,
        actor: Annotated[Actor, Depends(intake_actor)],
        handler: Annotated[
            AcceptSupportIntakeCommandHandler, Depends(Provide[Container.accept_intake])
        ],
        request: Request,
        response: Response,
        enabled: Annotated[
            bool, Depends(Provide[Container.config.support_intakes_enabled])
        ],
    ) -> IntakeView:
        if not enabled:
            raise ApiError(
                status_code=503,
                code="intakes_unavailable",
                message="Приём обращений недоступен",
            )
        result = await handler.execute(
            AcceptSupportIntakeCommand(
                actor.id, idempotency_key, payload.subject, body=payload.body
            )
        )
        return _accepted(request, response, _intake_view(result))

    @router.post("/voice", status_code=202)
    @router_v2.post("/voice", status_code=202)
    @inject
    async def voice_intake(
        idempotency_key: IdempotencyKey,
        actor: Annotated[Actor, Depends(intake_actor)],
        handler: Annotated[
            AcceptSupportIntakeCommandHandler, Depends(Provide[Container.accept_intake])
        ],
        request: Request,
        response: Response,
        subject_header: Annotated[
            str, Header(alias="X-Support-Subject", max_length=2400)
        ],
        enabled: Annotated[
            bool, Depends(Provide[Container.config.support_intakes_enabled])
        ],
        storage: Annotated[
            AudioStorage | None, Depends(Provide[Container.audio_storage])
        ],
    ) -> IntakeView:
        if storage is None or not enabled:
            raise ApiError(
                status_code=503,
                code="intakes_unavailable",
                message="Приём аудио недоступен",
            )
        subject = unquote(subject_header).strip()
        if error := validate_intake_identity(actor.id, idempotency_key, subject):
            raise _api_error(error)
        audio = bytearray()
        async for chunk in request.stream():
            if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
                raise ApiError(
                    status_code=413,
                    code="audio_too_large",
                    message="Аудио превышает 8 МБ",
                )
            audio.extend(chunk)
        if not audio:
            raise ApiError(
                status_code=400, code="empty_audio", message="Аудио отсутствует"
            )
        result = await handler.execute(
            AcceptSupportIntakeCommand(
                actor.id, idempotency_key, subject, audio=bytes(audio)
            )
        )
        return _accepted(request, response, _intake_view(result))

    @router.get("/{intake_id}")
    @router_v2.get("/{intake_id}")
    @inject
    async def intake_status(
        intake_id: UUID,
        actor: Annotated[Actor, Depends(intake_actor)],
        handler: Annotated[
            GetSupportIntakeQueryHandler, Depends(Provide[Container.get_intake])
        ],
        response: Response,
    ) -> IntakeView:
        result = await handler.execute(GetSupportIntakeQuery(intake_id, actor.id))
        view = _intake_view(result)
        response.headers["Cache-Control"] = "no-store"
        return view

    return router, router_v2, intake_actor
