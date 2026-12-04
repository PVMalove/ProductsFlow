import asyncio
from contextlib import suppress
from random import uniform
from time import monotonic
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Query, Request, Response, WebSocket
from fastapi.responses import JSONResponse
from kernel_platform.http.errors import ApiError
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocketDisconnect

from contracts.ticket import TicketView
from core.application.queries import ListAdminTicketsQuery
from core.application.views import ticket_view
from hosts.http_api.dependencies import ListAdminTicketsDI
from infrastructure.board_signals import BoardSignals
from infrastructure.db.user_projection import SqlUserProjection
from infrastructure.security.tokens import verified_user_id
from infrastructure.settings import settings

router = APIRouter(prefix="/api/v1/support")
_COOKIE = "productsflow_support_session"
_COOKIE_PATH = "/api/v1/support"
_FORBIDDEN = ApiError(
    status_code=403, code="forbidden", message="Требуется оператор поддержки"
)


def _same_origin(connection: HTTPConnection) -> bool:
    origin = connection.headers.getlist("origin")
    configured = settings.support_public_origin.rstrip("/")
    return bool(configured and len(origin) == 1 and origin[0] == configured)


def _same_origin_read(request: Request) -> bool:
    if "origin" in request.headers:
        return _same_origin(request)
    return bool(
        settings.support_public_origin
        and request.headers.get("sec-fetch-site") == "same-origin"
    )


def _bearer(connection: HTTPConnection) -> str | None:
    header = connection.headers.getlist("authorization")
    if len(header) != 1:
        return None
    scheme, _, token = header[0].partition(" ")
    return token if scheme.lower() == "bearer" and 0 < len(token) <= 3800 else None


def _credentials(connection: HTTPConnection) -> str | None:
    if "authorization" in connection.headers:
        return _bearer(connection)
    return connection.cookies.get(_COOKIE)


def _user_id(token: str | None) -> UUID | None:
    if not token or len(token) > 3800:
        return None
    try:
        return verified_user_id(token, require_expiration=True)
    except jwt.PyJWTError, ValueError, KeyError, RuntimeError, OSError:
        return None


async def _operator(connection: HTTPConnection, user_id: UUID | None) -> bool:
    if user_id is None:
        return False
    async with connection.app.state.sessionmaker() as session:
        actor = await SqlUserProjection(session).get(user_id)
    return bool(
        actor and actor.is_active and not actor.deleted and actor.role == "admin"
    )


def _secure_cookie() -> bool:
    return settings.support_public_origin.startswith("https://")


@router.post("/session", status_code=204)
async def start_session(request: Request) -> Response:
    token = _bearer(request)
    if (
        token is None
        or not _same_origin(request)
        or not await _operator(request, _user_id(token))
    ):
        raise _FORBIDDEN
    response = Response(status_code=204)
    response.set_cookie(
        _COOKIE,
        token,
        path=_COOKIE_PATH,
        secure=_secure_cookie(),
        httponly=True,
        samesite="strict",
    )
    return response


@router.delete("/session", status_code=204)
async def end_session(request: Request) -> Response:
    if not _same_origin(request):
        raise _FORBIDDEN
    response = Response(status_code=204)
    response.delete_cookie(
        _COOKIE,
        path=_COOKIE_PATH,
        secure=_secure_cookie(),
        httponly=True,
        samesite="strict",
    )
    return response


@router.get("/session")
async def current_session(request: Request, response: Response) -> dict[str, object]:
    user_id = _user_id(_credentials(request))
    if not _same_origin_read(request) or not await _operator(request, user_id):
        raise _FORBIDDEN
    response.headers["Cache-Control"] = "no-store"
    return {"user_id": user_id, "role": "admin", "is_operator": True}


@router.get("/board")
async def read_board(
    request: Request,
    response: Response,
    handler: ListAdminTicketsDI,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[TicketView]:
    if (
        _bearer(request) is None and not _same_origin_read(request)
    ) or not await _operator(request, _user_id(_credentials(request))):
        raise _FORBIDDEN
    result = await handler.execute(ListAdminTicketsQuery(limit=limit, is_admin=True))
    response.headers["Cache-Control"] = "no-store"
    return [ticket_view(ticket) for ticket in result.value.items]


async def _read_until_disconnect(socket: WebSocket) -> None:
    while (await socket.receive())["type"] != "websocket.disconnect":
        pass


async def _send_frames(
    socket: WebSocket, signal: asyncio.Event, token: str | None
) -> None:
    revalidate_at = monotonic() + uniform(60, 70)
    while True:
        frame = "ping"
        try:
            async with asyncio.timeout(25):
                await signal.wait()
            signal.clear()
            frame = "board.changed"
        except TimeoutError:
            pass
        user_id = _user_id(token)
        if user_id is None:
            await socket.close(code=1008, reason="session expired")
            return
        if monotonic() >= revalidate_at:
            if not await _operator(socket, user_id):
                await socket.close(code=1008, reason="session expired")
                return
            revalidate_at = monotonic() + uniform(60, 70)
        async with asyncio.timeout(8):
            await socket.send_json({"type": frame})


@router.websocket("/ws")
async def board_websocket(socket: WebSocket) -> None:
    token = _credentials(socket)
    if not _same_origin(socket) or not await _operator(socket, _user_id(token)):
        await socket.close(code=1008)
        return
    signals: BoardSignals | None = getattr(socket.app.state, "board_signals", None)
    if signals is None:
        await socket.send_denial_response(JSONResponse(status_code=503, content={}))
        return
    with signals.subscription() as signal:
        if signal is None:
            await socket.send_denial_response(JSONResponse(status_code=503, content={}))
            return
        await socket.accept()
        read_task = asyncio.create_task(_read_until_disconnect(socket))
        send_task = asyncio.create_task(_send_frames(socket, signal, token))
        tasks = (read_task, send_task)
        try:
            finished, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in finished:
                task.result()
        except SQLAlchemyError, TimeoutError:
            with suppress(WebSocketDisconnect, RuntimeError):
                await socket.close(code=1013)
        except WebSocketDisconnect:
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
