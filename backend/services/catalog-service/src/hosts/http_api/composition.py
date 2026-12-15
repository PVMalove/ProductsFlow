"""Wire a private set of route callables and close the session after HTTP."""

from collections.abc import Callable
from types import ModuleType

from fastapi import APIRouter
from fastapi.routing import APIRoute
from starlette.types import ASGIApp, Receive, Scope, Send

from core.container import Container, resources


def wire_http(
    container: Container, routers: tuple[APIRouter, ...], *dependencies: object
) -> Callable[[ASGIApp], ASGIApp]:
    class RequestScope:
        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http" and scope["path"] not in {
                "/metrics",
                "/health/live",
                "/health/ready",
                "/docs",
                "/redoc",
                "/openapi.json",
                "/api/v2/catalog/openapi.json",
            }:
                # Close only the request session. Its engine belongs to the lifespan.
                async with resources(container.request_session):
                    await self.app(scope, receive, send)
            else:
                await self.app(scope, receive, send)

    # Dependency Injector wires functions by object identity. Each application
    # creates these functions anew so wiring a test app cannot rebind another app.
    bindings = ModuleType("catalog_http_wiring")
    for number, dependency in enumerate(
        (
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
