import asyncio
from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from kernel_platform.http.errors import ApiError
from kernel_platform.security import Actor
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError

from hosts.http_api.auth import UserProjectionDI, get_current_actor
from hosts.http_api.problem_route import SupportProblemRoute
from hosts.http_api.session import DbSessionDI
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
from infrastructure.settings import settings

router = APIRouter(prefix="/api/v1/support/intakes")
router_v2 = APIRouter(
    prefix="/api/v2/support/intakes", tags=["intakes"], route_class=SupportProblemRoute
)
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


async def intake_actor(request: Request, projection: UserProjectionDI) -> Actor:
    if "authorization" not in request.headers:
        valid_origin = (
            same_origin_read(request)
            if request.method == "GET"
            else same_origin(request)
        )
        if not valid_origin:
            raise ApiError(
                status_code=403,
                code="forbidden",
                message="Недопустимый источник запроса",
            )
    subject = verified_subject(credentials(request))
    if subject is None:
        raise ApiError(
            status_code=401, code="unauthenticated", message="Требуется авторизация"
        )
    return await get_current_actor(subject, projection)


IntakeActor = Annotated[Actor, Depends(intake_actor)]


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


async def _wake(request: Request, intake_id: UUID) -> None:
    redis: Redis | None = getattr(request.app.state, "intake_redis", None)
    if redis is not None:
        try:
            async with asyncio.timeout(0.5):
                await redis.xadd(
                    settings.support_intake_stream, {"id": str(intake_id)}, maxlen=4096
                )
        except RedisError, TimeoutError:
            pass


def _accepted(request: Request, response: Response, view: IntakeView) -> IntakeView:
    parent = request.url.path.rsplit("/", 1)[0]
    response.headers["Location"] = f"{parent}/{view.id}"
    response.headers["Cache-Control"] = "no-store"
    return view


@router.post("/text", status_code=202)
@router_v2.post("/text", status_code=202)
async def text_intake(
    payload: TextInput,
    idempotency_key: IdempotencyKey,
    actor: IntakeActor,
    session: DbSessionDI,
    request: Request,
    response: Response,
) -> IntakeView:
    if not settings.support_intakes_enabled:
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
    await _wake(request, view.id)
    return _accepted(request, response, view)


@router.post("/voice", status_code=202)
@router_v2.post("/voice", status_code=202)
async def voice_intake(
    idempotency_key: IdempotencyKey,
    actor: IntakeActor,
    session: DbSessionDI,
    request: Request,
    response: Response,
    subject_header: Annotated[str, Header(alias="X-Support-Subject", max_length=2400)],
) -> IntakeView:
    storage: AudioStorage | None = getattr(request.app.state, "audio_storage", None)
    if storage is None or not settings.support_intakes_enabled:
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
                status_code=413, code="audio_too_large", message="Аудио превышает 8 МБ"
            )
        audio.extend(chunk)
    if not audio:
        raise ApiError(status_code=400, code="empty_audio", message="Аудио отсутствует")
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
        # The object key is stable across retries. Hold the row lock until the upload
        # becomes visible to workers so a concurrent retry cannot restore deleted audio.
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
        await _wake(request, pending.id)
    return _accepted(request, response, pending)


@router.get("/{intake_id}")
@router_v2.get("/{intake_id}")
async def intake_status(
    intake_id: UUID,
    actor: IntakeActor,
    session: DbSessionDI,
    response: Response,
) -> IntakeView:
    row = await session.get(IntakeRow, intake_id)
    if row is None or row.user_id != actor.id:
        raise ApiError(
            status_code=404, code="intake_not_found", message="Обращение не найдено"
        )
    response.headers["Cache-Control"] = "no-store"
    return _view(row)
