"""Tenant-scoped checkout snapshots from the C# SQL Server writer schema."""

from collections.abc import Sequence
from datetime import UTC
from uuid import UUID

from sqlalchemy import DateTime, Uuid, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import TextualSelect

from core.application.queries.batch_checkout_quotes import CheckoutQuoteSnapshot
from core.domain.entities.product import Product
from core.domain.value_objects.product_id import ProductId

_MEMBERSHIP = text("""
    SELECT 1 FROM dbo.catalog_tenant_memberships WITH (HOLDLOCK)
    WHERE tenant_id = :tenant AND user_id = :actor
    """).bindparams(bindparam("tenant", type_=Uuid), bindparam("actor", type_=Uuid))

_PRODUCTS = """
    SELECT p.id, p.name, p.description, p.price, p.category, p.user_id,
           p.is_active, p.search_revision, p.created_at, o.is_active AS owner_active,
           CAST(p.price * 100 AS bigint) AS unit_price_kopecks
    FROM dbo.products AS p
    LEFT JOIN dbo.owner_read_model AS o ON o.user_id = p.user_id
    WHERE p.id IN :product_ids AND
    """


def _snapshots_sql(tenant: bool) -> TextualSelect:
    if tenant:
        return (
            text(_PRODUCTS + "p.tenant_id = :tenant")
            .bindparams(
                bindparam("tenant", type_=Uuid),
                bindparam("product_ids", expanding=True, type_=Uuid),
            )
            .columns(id=Uuid, user_id=Uuid, created_at=DateTime(timezone=True))
        )
    return (
        text(_PRODUCTS + "p.tenant_id IS NULL")
        .bindparams(
            bindparam("product_ids", expanding=True, type_=Uuid),
        )
        .columns(id=Uuid, user_id=Uuid, created_at=DateTime(timezone=True))
    )


_TENANT_PRODUCTS = _snapshots_sql(True)
_LEGACY_PRODUCTS = _snapshots_sql(False)


class SqlServerCheckoutRepository:
    def __init__(self, session: AsyncSession, tenant: UUID | None) -> None:
        self._session = session
        self._tenant = tenant

    async def allows(self, actor: UUID) -> bool:
        if self._tenant is None:
            return True
        return bool(
            await self._session.scalar(
                _MEMBERSHIP, {"tenant": self._tenant, "actor": actor}
            )
        )

    async def get_checkout_snapshots(
        self, product_ids: Sequence[UUID]
    ) -> dict[UUID, CheckoutQuoteSnapshot]:
        statement = _LEGACY_PRODUCTS
        params: dict[str, object] = {"product_ids": product_ids}
        if self._tenant is not None:
            statement = _TENANT_PRODUCTS
            params["tenant"] = self._tenant
        rows = (await self._session.execute(statement, params)).mappings()
        return {
            row["id"]: CheckoutQuoteSnapshot(
                Product.reconstitute(
                    ProductId.create(row["id"]),
                    name=row["name"],
                    description=row["description"],
                    price=float(row["price"]),
                    category=row["category"],
                    user_id=row["user_id"],
                    is_active=bool(row["is_active"]),
                    search_revision=row["search_revision"],
                    created_at=row["created_at"].astimezone(UTC).replace(tzinfo=None),
                ),
                bool(row["owner_active"]),
                row["unit_price_kopecks"],
            )
            for row in rows
        }
