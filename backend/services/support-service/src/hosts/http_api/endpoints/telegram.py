import hmac
import json
import re
from collections.abc import Awaitable, Callable
from typing import Annotated, TypeGuard

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Request, Response
from kernel_platform.http.errors import ApiError, status_code_for_error_type
from kernel_platform.security import Actor
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.commands.issue_telegram_grant import (
    IssueTelegramGrantCommand,
    IssueTelegramGrantCommandHandler,
)
from core.container import Container
from infrastructure.audio.storage import MAX_AUDIO_BYTES
from infrastructure.db.telegram import accept_update

_MAX_BODY = 64 * 1024
_SECRET_HEADER = "x-telegram-bot-api-secret-token"
_MAX_ID = 2**63 - 1
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")


def _secret(secret: str) -> str:
    if not secret:
        raise ApiError(
            status_code=503,
            code="telegram_unavailable",
            message="Приём обращений из Telegram недоступен",
        )
    return secret


def _valid_id(value: object) -> TypeGuard[int]:
    return type(value) is int and 0 < value <= _MAX_ID


def build_router(actor_dependency: Callable[..., Awaitable[Actor]]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/support/telegram")

    @router.post("/grants")
    @inject
    async def telegram_grant(
        secret_value: Annotated[str, Depends(Provide[Container.telegram_secret])],
        actor: Annotated[Actor, Depends(actor_dependency)],
        handler: Annotated[
            IssueTelegramGrantCommandHandler,
            Depends(Provide[Container.issue_telegram_grant]),
        ],
        response: Response,
    ) -> dict[str, str]:
        _secret(secret_value)
        result = await handler.execute(IssueTelegramGrantCommand(actor.id))
        if result.is_err:
            error = result.error
            status = (
                503
                if error.code == "telegram_unavailable"
                else status_code_for_error_type(error.type)
            )
            raise ApiError(
                status_code=status, code=error.code, message=error.description
            )
        response.headers["Cache-Control"] = "no-store"
        return {"code": result.value}

    async def _read_json(request: Request) -> dict:
        if (
            request.headers.get("content-type", "").partition(";")[0].strip()
            != "application/json"
        ):
            raise ApiError(
                status_code=415, code="invalid_content_type", message="Ожидается JSON"
            )
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > _MAX_BODY:
                raise ApiError(
                    status_code=413,
                    code="webhook_too_large",
                    message="Обновление слишком большое",
                )
            body.extend(chunk)
        try:
            data = json.loads(body)
            if not isinstance(data, dict) or not _valid_id(data.get("update_id")):
                raise ValueError
            return data
        except ValueError, UnicodeError, RecursionError:
            raise ApiError(
                status_code=400,
                code="invalid_webhook_payload",
                message="Некорректное обновление Telegram",
            ) from None

    @router.post("/webhook")
    @inject
    async def telegram_webhook(
        request: Request,
        secret_value: Annotated[str, Depends(Provide[Container.telegram_secret])],
        session: Annotated[AsyncSession, Depends(Provide[Container.request_session])],
    ) -> dict[str, str | int]:
        secret = _secret(secret_value)
        provided = request.headers.getlist(_SECRET_HEADER)
        if len(provided) != 1 or not hmac.compare_digest(
            secret.encode(), provided[0].encode()
        ):
            raise ApiError(
                status_code=401,
                code="unauthenticated",
                message="Неверный секрет Telegram",
            )
        update = await _read_json(request)
        update_id = update["update_id"]
        message = update.get("message")
        if isinstance(message, dict):
            chat, sender = message.get("chat"), message.get("from")
            if (
                isinstance(chat, dict)
                and chat.get("type") == "private"
                and _valid_id(chat.get("id"))
                and isinstance(sender, dict)
                and sender.get("id") == chat["id"]
            ):
                body = message.get("text")
                if (
                    isinstance(body, str)
                    and "\x00" not in body
                    and 0 < len(body.strip()) <= 10_000
                ):
                    await accept_update(
                        session, update_id, chat["id"], body=body.strip()
                    )
                    await session.commit()
                else:
                    file_id = _voice_id(message.get("voice"))
                    if file_id is not None:
                        await accept_update(
                            session, update_id, chat["id"], voice_file_id=file_id
                        )
                        await session.commit()
        return {"status": "accepted", "update_id": update_id}

    def _voice_id(value: object) -> str | None:
        if not isinstance(value, dict):
            return None
        duration, size, file_id = (
            value.get("duration"),
            value.get("file_size"),
            value.get("file_id"),
        )
        if (
            not _valid_id(duration)
            or duration > 120
            or (size is not None and (not _valid_id(size) or size > MAX_AUDIO_BYTES))
            or not isinstance(file_id, str)
            or not _FILE_ID.fullmatch(file_id)
        ):
            return None
        return file_id

    return router
