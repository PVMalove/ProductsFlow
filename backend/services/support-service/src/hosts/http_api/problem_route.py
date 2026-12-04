from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from kernel_platform.http.problem_details import ProblemRoute, problem_response

from core.application.errors import ApplicationError


class SupportProblemRoute(ProblemRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                response = await handle(request)
            except ApplicationError as error:
                return problem_response(
                    request, error.status_code, error.code, detail=error.message
                )
            response.headers["Cache-Control"] = "no-store"
            return response

        return route
