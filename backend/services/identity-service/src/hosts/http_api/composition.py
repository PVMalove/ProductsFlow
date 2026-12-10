"""Wire a private set of route callables and close the session after HTTP."""

from collections.abc import Callable
from types import ModuleType

from dependency_injector.wiring import Closing, Provide, inject
from fastapi import APIRouter
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import ASGIApp, Receive, Scope, Send

from core.container import Container


def wire_http(
    container: Container, routers: tuple[APIRouter, ...], *dependencies: object
) -> Callable[[ASGIApp], ASGIApp]:
    @inject
    async def serve(
        app: ASGIApp,
        scope: Scope,
        receive: Receive,
        send: Send,
        _session: AsyncSession = Closing[Provide[Container.request_session]],
    ) -> None:
        await app(scope, receive, send)

    class RequestScope:
        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http" and scope["path"] not in {
                "/metrics",
                "/docs",
                "/redoc",
                "/openapi.json",
                "/api/v2/identity/openapi.json",
                "/.well-known/jwks.json",
            }:
                await serve(self.app, scope, receive, send)
            else:
                await self.app(scope, receive, send)

    # Dependency Injector wires functions by object identity. Each application
    # creates these functions anew so wiring a test app cannot rebind another app.
    bindings = ModuleType("identity_http_wiring")
    for number, dependency in enumerate(
        (
            serve,
            *dependencies,
            *(
                route.endpoint
                for router in routers
                for route in router.routes
                if isinstance(route, APIRoute)
            ),
        )
    ):
        setattr(bindings, f"binding_{number}", dependency)
    container.wire(modules=[bindings], warn_unresolved=True)
    return RequestScope
