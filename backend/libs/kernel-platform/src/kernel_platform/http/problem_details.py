from collections.abc import Callable, Coroutine, Mapping
from http import HTTPStatus
from typing import Any, ClassVar

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from kernel_platform.http.errors import ApiError


class ProblemDetails(BaseModel):
    media_type: ClassVar[str] = "application/problem+json"

    type: str = "about:blank"
    title: str
    status: int
    code: str
    request_id: str | None = None
    detail: str | None = None


class ProblemRoute(APIRoute):
    """Serialize expected route errors as RFC 9457 Problem Details."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handle(request)
            except ApiError as error:
                return problem_response(
                    request, error.status_code, error.code, detail=error.message
                )
            except RequestValidationError as error:
                if any(item["type"] == "json_invalid" for item in error.errors()):
                    return problem_response(request, 400, "invalid_json")
                return problem_response(request, 422, "invalid_request")
            except HTTPException as error:
                return problem_response(
                    request,
                    error.status_code,
                    f"http_{error.status_code}",
                    headers=error.headers,
                )

        return route


def problem_response(
    request: Request,
    status: int,
    code: str,
    *,
    detail: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    response_headers = dict(headers or {})
    if status == 401 and not any(
        key.lower() == "www-authenticate" for key in response_headers
    ):
        response_headers["WWW-Authenticate"] = "Bearer"
    response_headers.setdefault("Cache-Control", "no-store")
    problem = ProblemDetails(
        title=HTTPStatus(status).phrase,
        status=status,
        code=code,
        request_id=getattr(request.state, "request_id", None),
        detail=detail,
    )
    return JSONResponse(
        status_code=status,
        content=problem.model_dump(exclude_none=True),
        media_type=ProblemDetails.media_type,
        headers=response_headers,
    )
