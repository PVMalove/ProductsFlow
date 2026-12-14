"""Audit views over the SQL Server Catalog history."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.ports import ProductAuditAction, ProductAuditEntry
from core.application.tenant_scope import get_catalog_tenant
from infrastructure.sqlserver.products import tenant_scope
from infrastructure.sqlserver.schema import audit


def _actor(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value is not None else None
    except ValueError:
        return None


class SqlServerProductAuditReader:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_product(self, product_id: UUID) -> list[ProductAuditEntry]:
        rows = (
            await self._session.execute(
                select(audit)
                .where(
                    audit.c.product_id == product_id,
                    tenant_scope(audit.c.tenant_id, get_catalog_tenant()),
                )
                .order_by(audit.c.created_at.desc(), audit.c.id.desc())
            )
        ).mappings()
        return [
            ProductAuditEntry(
                id=row["id"],
                product_id=row["product_id"],
                actor_user_id=_actor(row["actor_user_id"]),
                action=ProductAuditAction(row["action"]),
                description=row["description"],
                created_at=row["created_at"],
            )
            for row in rows
        ]
