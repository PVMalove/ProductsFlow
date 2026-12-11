import asyncio
from collections.abc import Callable
from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Header, Request, Response
from kernel_platform.http.errors import ApiError
from kernel_platform.security import Actor
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.ports import UserProjectionPort
from core.container import Container
from hosts.http_api.auth import resolve_actor
from hosts.http_api.problem_route import SupportProblemRoute
from hosts.http_api.support_credentials import (
    credentials,
    same_origin,
    same_origin_read,
    verified_subject,
)
from infrastructure.audio.storage import (
    MAX_AUDIO_BYTES,
    AudioStorage,
    AudioStorageError,
)
from infrastructure.db.entity_configurations.models import IntakeRow
from infrastructure.db.intakes import IntakeConflict, accept


class TextInput(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)


class IntakeView(BaseModel):
    id: UUID
    status: str
    ticket_id: UUID | None
    failure_code: str | None


def _view(row: IntakeRow) -> IntakeView:
    return IntakeView(
        id=row.id,
        status=row.status,
        ticket_id=row.ticket_id,
        failure_code=row.failure_code,
    )


def _valid(key: UUID, subject: str) -> None:
    if not key.int or not 0 < len(subject) <= 200 or "\x00" in subject:
        raise ApiError(
            status_code=400, code="invalid_intake", message="Некорректное обращение"
        )


async def _wake(redis: Redis | None, stream: str, intake_id: UUID) -> None:
    if redis is not None:
        try:
            async with asyncio.timeout(0.5):
                await redis.xadd(stream, {"id": str(intake_id)}, maxlen=4096)
        except RedisError, TimeoutError:
            pass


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
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
        request: Request,
        response: Response,
        enabled: Annotated[
            bool, Depends(Provide[Container.config.support_intakes_enabled])
        ],
        redis: Annotated[Redis | None, Depends(Provide[Container.redis])],
        stream: Annotated[
            str, Depends(Provide[Container.config.support_intake_stream])
        ],
    ) -> IntakeView:
        if not enabled:
            raise ApiError(
                status_code=503,
                code="intakes_unavailable",
                message="Приём обращений недоступен",
            )
        subject, body = payload.subject.strip(), payload.body.strip()
        _valid(idempotency_key, subject)
        if not body or "\x00" in body:
            raise ApiError(
                status_code=400, code="invalid_intake", message="Текст обращения пуст"
            )
        try:
            row = await accept(
                session,
                user_id=actor.id,
                request_key=idempotency_key,
                subject=subject,
                body=body,
            )
        except IntakeConflict:
            raise ApiError(
                status_code=409,
                code="idempotency_key_conflict",
                message="Ключ уже использован",
            ) from None
        view = _view(row)
        await session.commit()
        await _wake(redis, stream, view.id)
        return _accepted(request, response, view)

    @router.post("/voice", status_code=202)
    @router_v2.post("/voice", status_code=202)
    @inject
    async def voice_intake(
        idempotency_key: IdempotencyKey,
        actor: Annotated[Actor, Depends(intake_actor)],
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
        request: Request,
        response: Response,
        subject_header: Annotated[
            str, Header(alias="X-Support-Subject", max_length=2400)
        ],
        enabled: Annotated[
            bool, Depends(Provide[Container.config.support_intakes_enabled])
        ],
        redis: Annotated[Redis | None, Depends(Provide[Container.redis])],
        stream: Annotated[
            str, Depends(Provide[Container.config.support_intake_stream])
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
        _valid(idempotency_key, subject)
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
        raw = bytes(audio)
        try:
            row = await accept(
                session,
                user_id=actor.id,
                request_key=idempotency_key,
                subject=subject,
                audio=raw,
            )
        except IntakeConflict:
            raise ApiError(
                status_code=409,
                code="idempotency_key_conflict",
                message="Ключ уже использован",
            ) from None

        pending = _view(row)
        await session.commit()
        if pending.status == "uploading":
            # Keep the row locked until workers can see the uploaded object.
            # The stable key and lock prevent retries from restoring deleted audio.
            async with session.begin():
                updated = await session.get(
                    IntakeRow, pending.id, with_for_update=True, populate_existing=True
                )
                assert updated is not None
                if updated.status == "uploading":
                    try:
                        async with asyncio.timeout(20):
                            await storage.put(updated.id, raw)
                    except AudioStorageError, TimeoutError:
                        raise ApiError(
                            status_code=503,
                            code="audio_storage_unavailable",
                            message="Хранилище аудио недоступно",
                        ) from None
                    updated.status = "queued"
                pending = _view(updated)
            await _wake(redis, stream, pending.id)
        return _accepted(request, response, pending)

    @router.get("/{intake_id}")
    @router_v2.get("/{intake_id}")
    @inject
    async def intake_status(
        intake_id: UUID,
        actor: Annotated[Actor, Depends(intake_actor)],
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
        response: Response,
    ) -> IntakeView:
        row = await session.get(IntakeRow, intake_id)
        if row is None or row.user_id != actor.id:
            raise ApiError(
                status_code=404, code="intake_not_found", message="Обращение не найдено"
            )
        response.headers["Cache-Control"] = "no-store"
        return _view(row)

    return router, router_v2, intake_actor
