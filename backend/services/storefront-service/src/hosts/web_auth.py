import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from infrastructure.web_sessions import WebAuthFailure, WebSession, WebSessions

_AUTH_COOKIE = "__Host-pf_session"
_LOGIN_COOKIE = "__Host-pf_oidc"
router = APIRouter(prefix="/api/web/v1/auth")


class SessionView(BaseModel):
    authenticated: bool
    csrf_token: str | None = None


def web_sessions(request: Request) -> WebSessions:
    sessions: WebSessions | None = getattr(request.app.state, "web_sessions", None)
    if sessions is None:
        raise WebAuthFailure("session_unavailable", 503)
    return sessions


async def browser_session(
    request: Request, *, require_csrf: bool
) -> tuple[str, WebSession]:
    sessions = web_sessions(request)
    sid = request.cookies.get(_AUTH_COOKIE, "")
    session = await sessions.fetch(sid, refresh=False)
    if session is None:
        raise WebAuthFailure("authentication_required", 401)
    if require_csrf:
        supplied = request.headers.getlist("x-csrf-token")
        origins = request.headers.getlist("origin")
        if (
            origins != [sessions.origin]
            or len(supplied) != 1
            or not supplied[0].isascii()
            or not hmac.compare_digest(supplied[0], session.csrf_token)
        ):
            raise WebAuthFailure("csrf_failed", 403)
    if request.url.path == "/api/web/v1/auth/logout":
        return sid, session
    current = await sessions.fetch(sid, refresh=True)
    if current is None:
        raise WebAuthFailure("authentication_required", 401)
    return sid, current


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        _AUTH_COOKIE, token, secure=True, httponly=True, samesite="lax", path="/"
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        _AUTH_COOKIE, path="/", secure=True, httponly=True, samesite="lax"
    )


@router.get("/login")
async def login(
    request: Request, return_to: Annotated[str, Query(max_length=2048)] = "/"
) -> RedirectResponse:
    location, cookie = await web_sessions(request).login(return_to)
    response = RedirectResponse(
        location, status_code=302, headers={"Cache-Control": "no-store"}
    )
    response.set_cookie(
        _LOGIN_COOKIE,
        cookie,
        max_age=300,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return response


@router.get("/callback")
async def callback(
    request: Request,
    code: Annotated[str, Query(min_length=1, max_length=4096)],
    state: Annotated[str, Query(min_length=1, max_length=100)],
) -> RedirectResponse:
    sid, location = await web_sessions(request).callback(
        code,
        state,
        request.cookies.get(_LOGIN_COOKIE, ""),
        request.cookies.get(_AUTH_COOKIE, ""),
    )
    response = RedirectResponse(
        location, status_code=302, headers={"Cache-Control": "no-store"}
    )
    response.delete_cookie(
        _LOGIN_COOKIE, path="/", httponly=True, secure=True, samesite="lax"
    )
    set_session_cookie(response, sid)
    return response


@router.get("/session")
async def session(request: Request, response: Response) -> SessionView:
    sid = request.cookies.get(_AUTH_COOKIE, "")
    response.headers["Cache-Control"] = "no-store"
    if not sid:
        return SessionView(authenticated=False)
    current = await web_sessions(request).fetch(sid, refresh=True)
    if current is None:
        clear_session_cookie(response)
        return SessionView(authenticated=False)
    return SessionView(authenticated=True, csrf_token=current.csrf_token)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, sessions: Annotated[WebSessions, Depends(web_sessions)]
) -> Response:
    sid, _ = await browser_session(request, require_csrf=True)
    await sessions.logout(sid)
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    clear_session_cookie(response)
    return response
