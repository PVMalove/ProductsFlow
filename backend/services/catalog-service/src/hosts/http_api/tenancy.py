"""Resolve and authorize the tenant before dispatching Catalog routes."""

from collections.abc import AsyncIterator, Callable

from fastapi import HTTPException, Request

from core.application.tenant_scope import (
    CATALOG_TENANT_HEADER,
    bind_catalog_tenant,
    parse_catalog_tenant,
)
from core.container import Container, resolve
from hosts.http_api.auth import authenticate_request
from infrastructure.db.tenancy import is_tenant_member
from infrastructure.sqlserver.checkout import SqlServerCheckoutRepository

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def build_tenant_dependency(graph: Container) -> Callable[..., AsyncIterator[None]]:
    async def tenant_request(request: Request) -> AsyncIterator[None]:
        tenant = None
        if graph.config.catalog_tenant_required():
            try:
                tenant = parse_catalog_tenant(
                    request.headers.getlist(CATALOG_TENANT_HEADER)
                )
            except ValueError:
                raise HTTPException(400, "invalid_catalog_tenant") from None

            if "authorization" in request.headers:
                identity = await resolve(graph.identity)
                actor = await authenticate_request(request, identity)
                session = await resolve(graph.request_session)
                if session.bind is not None and session.bind.dialect.name == "mssql":
                    allowed = await SqlServerCheckoutRepository(session, tenant).allows(
                        actor.user_id
                    )
                else:
                    allowed = await is_tenant_member(
                        session,
                        tenant,
                        actor.user_id,
                        for_write=request.method not in _READ_METHODS,
                    )
                if not allowed:
                    raise HTTPException(403, "tenant_access_denied")

        with bind_catalog_tenant(tenant):
            yield

    return tenant_request
