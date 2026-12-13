"""Keep tenant scope with the request session and its write transaction."""

from uuid import UUID

from persistence_postgres.outbox.models import Base
from sqlalchemy import event, select
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    Mapped,
    ORMExecuteState,
    Session,
    mapped_column,
    with_loader_criteria,
)

from core.application.tenant_scope import catalog_tenant_scope


class TenantScopedRow:
    tenant_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))


class CatalogTenantMembership(Base):
    __tablename__ = "catalog_tenant_memberships"

    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)


async def is_tenant_member(
    session: AsyncSession, tenant: UUID, actor: UUID, *, for_write: bool = False
) -> bool:
    statement = select(CatalogTenantMembership.user_id).where(
        CatalogTenantMembership.tenant_id == tenant,
        CatalogTenantMembership.user_id == actor,
    )
    if for_write:
        statement = statement.with_for_update()
    return await session.scalar(statement) is not None


@event.listens_for(Session, "do_orm_execute")
def _filter_tenant(state: ORMExecuteState) -> None:
    scope = catalog_tenant_scope.get()
    if scope is None:
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return

    tenant = scope.tenant_id
    options = (
        with_loader_criteria(
            TenantScopedRow, lambda row: row.tenant_id.is_(None), include_aliases=True
        )
        if tenant is None
        else with_loader_criteria(
            TenantScopedRow, lambda row: row.tenant_id == tenant, include_aliases=True
        )
    )
    state.statement = state.statement.options(options)
