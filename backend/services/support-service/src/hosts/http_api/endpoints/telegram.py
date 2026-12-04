import hmac
import json

from fastapi import APIRouter, Request, Response
from kernel_platform.http.errors import ApiError

from hosts.http_api.auth import RequiredActor
from hosts.http_api.session import DbSessionDI
from infrastructure.db.telegram import accept_update, issue_grant

router = APIRouter(prefix="/api/v1/support/telegram")
_MAX_BODY = 64 * 1024
_SECRET_HEADER = "x-telegram-bot-api-secret-token"
_MAX_ID = 2**63 - 1


def _secret(request: Request) -> str:
    secret: str = getattr(request.app.state, "telegram_secret", "")
    if not secret:
        raise ApiError(
            status_code=503,
            code="telegram_unavailable",
            message="Приём обращений из Telegram недоступен",
        )
    return secret


def _valid_id(value: object) -> bool:
    return type(value) is int and 0 < value <= _MAX_ID


@router.post("/grants")
async def telegram_grant(
    request: Request, actor: RequiredActor, session: DbSessionDI, response: Response
) -> dict[str, str]:
    _secret(request)
    code = await issue_grant(session, actor.id)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"code": code}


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
async def telegram_webhook(
    request: Request, session: DbSessionDI
) -> dict[str, str | int]:
    secret = _secret(request)
    provided = request.headers.getlist(_SECRET_HEADER)
    if len(provided) != 1 or not hmac.compare_digest(
        secret.encode(), provided[0].encode()
    ):
        raise ApiError(
            status_code=401, code="unauthenticated", message="Неверный секрет Telegram"
        )
    update = await _read_json(request)
    update_id = update["update_id"]
    message = update.get("message")
    if isinstance(message, dict):
        chat, sender, body = (
            message.get("chat"),
            message.get("from"),
            message.get("text"),
        )
        if (
            isinstance(chat, dict)
            and chat.get("type") == "private"
            and _valid_id(chat.get("id"))
            and isinstance(sender, dict)
            and sender.get("id") == chat["id"]
            and isinstance(body, str)
            and 0 < len(body.strip()) <= 10_000
        ):
            await accept_update(session, update_id, chat["id"], body.strip())
            await session.commit()
    return {"status": "accepted", "update_id": update_id}
