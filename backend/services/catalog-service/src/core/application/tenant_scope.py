"""Tenant selection for the lifetime of a Catalog request."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID

CATALOG_TENANT_HEADER = "x-catalog-tenant"


@dataclass(frozen=True)
class CatalogTenantScope:
    tenant_id: UUID | None


catalog_tenant_scope: ContextVar[CatalogTenantScope | None] = ContextVar(
    "catalog_tenant_scope", default=None
)


def get_catalog_tenant() -> UUID | None:
    scope = catalog_tenant_scope.get()
    return None if scope is None else scope.tenant_id


@contextmanager
def bind_catalog_tenant(tenant: UUID | None) -> Iterator[None]:
    token = catalog_tenant_scope.set(CatalogTenantScope(tenant))
    try:
        yield
    finally:
        catalog_tenant_scope.reset(token)


def parse_catalog_tenant(headers: Sequence[str | bytes]) -> UUID:
    if len(headers) != 1 or not isinstance(raw := headers[0], str) or len(raw) != 36:
        raise ValueError("invalid_catalog_tenant")
    tenant = UUID(raw)
    if not tenant.int or str(tenant) != raw.lower():
        raise ValueError("invalid_catalog_tenant")
    return tenant
