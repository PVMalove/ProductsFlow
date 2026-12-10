from collections.abc import Callable
from uuid import UUID

import jwt
from fastapi import Request
from starlette.requests import HTTPConnection

_COOKIE = "productsflow_support_session"


def same_origin(connection: HTTPConnection, origin_url: str) -> bool:
    origin = connection.headers.getlist("origin")
    configured = origin_url.rstrip("/")
    return bool(configured and len(origin) == 1 and origin[0] == configured)


def same_origin_read(request: Request, origin_url: str) -> bool:
    if "origin" in request.headers:
        return same_origin(request, origin_url)
    return bool(origin_url and request.headers.get("sec-fetch-site") == "same-origin")


def bearer(connection: HTTPConnection) -> str | None:
    header = connection.headers.getlist("authorization")
    if len(header) != 1:
        return None
    scheme, _, token = header[0].partition(" ")
    return token if scheme.lower() == "bearer" and 0 < len(token) <= 3800 else None


def credentials(connection: HTTPConnection) -> str | None:
    if "authorization" in connection.headers:
        return bearer(connection)
    return connection.cookies.get(_COOKIE)


def verified_subject(token: str | None, verify: Callable[..., UUID]) -> UUID | None:
    if not token or len(token) > 3800:
        return None
    try:
        return verify(token, require_expiration=True)
    except jwt.PyJWTError, ValueError, KeyError, RuntimeError, OSError:
        return None
