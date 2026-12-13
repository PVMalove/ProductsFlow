"""Atomic projections into the PostgreSQL schema shared with C# Catalog."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, case, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.owner_lifecycle import OwnerLifecycleEvent
from infrastructure.read_model.events import (
    CatalogProductEvent,
    CatalogSnapshot,
    ImageMetadata,
    InventorySnapshot,
)
from infrastructure.read_model.models import (
    CatalogCardOwnerRow,
    CatalogCardRow,
    CatalogCardSaleRow,
)

_EMPTY_OWNER = UUID(int=0)


def _placeholder(product_id: UUID, *, status: str = "pending") -> dict[str, object]:
    return {
        "product_id": product_id,
        "name": "",
        "description": "",
        "price": 0,
        "category": "",
        "status": status,
        "created_at_utc": func.now(),
        "owner_id": _EMPTY_OWNER,
        "owner_role": "user",
        "owner_is_active": False,
    }


class PostgresCardProjector:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def apply_catalog(self, event: CatalogProductEvent) -> None:
        card = CatalogCardRow.__table__
        if isinstance(event, CatalogSnapshot):
            values: dict[str, object] = {
                "product_id": event.product_id,
                "name": event.name,
                "description": event.description,
                "price": event.price,
                "category": event.category,
                "status": event.status,
                "created_at_utc": event.created_at,
                "owner_id": event.user_id,
                "owner_role": "user",
                "owner_is_active": False,
            }
            set_columns: tuple[str, ...] = (
                "tenant_id",
                "name",
                "description",
                "price",
                "category",
                "status",
                "created_at_utc",
                "owner_id",
                "catalog_search_revision",
            )
        else:
            values = _placeholder(event.product_id, status="deleted")
            set_columns = ("tenant_id", "status", "catalog_search_revision")

        stmt = insert(CatalogCardRow).values(
            tenant_id=event.tenant_id,
            catalog_search_revision=event.search_revision,
            **values,
        )
        changes: dict[str, ColumnElement[object]] = {
            key: stmt.excluded[key] for key in set_columns
        }
        tenant_changed = card.c.tenant_id.is_distinct_from(stmt.excluded.tenant_id)
        if isinstance(event, CatalogSnapshot):
            for column in (
                "available_stock",
                "reserved_stock",
                "inventory_projection_version",
                "total_sold_count",
                "last_sold_at_utc",
                "order_projection_version",
            ):
                initial = None if column == "last_sold_at_utc" else 0
                changes[column] = case((tenant_changed, initial), else_=card.c[column])

        await self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=[card.c.product_id],
                set_=changes,
                where=(
                    or_(
                        ~tenant_changed,
                        card.c.tenant_id.is_(None) & (card.c.status == "pending"),
                    )
                    & (
                        card.c.catalog_search_revision
                        < stmt.excluded.catalog_search_revision
                    )
                ),
            )
        )

    async def apply_image(self, event: ImageMetadata) -> None:
        await self._session.execute(
            update(CatalogCardRow)
            .where(
                CatalogCardRow.product_id == event.product_id,
                CatalogCardRow.tenant_id.is_not_distinct_from(event.tenant_id),
            )
            .values(image_s3_key=event.key, image_updated_at_utc=event.updated_at)
        )

    async def apply_owner(self, event: OwnerLifecycleEvent) -> None:
        owner = CatalogCardOwnerRow.__table__
        stmt = insert(CatalogCardOwnerRow).values(
            identity_id=event.user_id,
            identity_role=event.role,
            identity_is_active=event.is_active,
            role_version=event.version if event.role is not None else 0,
            activity_version=event.version if event.is_active is not None else 0,
        )
        fields = stmt.excluded
        new_role = owner.c.role_version < fields.role_version
        new_activity = owner.c.activity_version < fields.activity_version
        await self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=[owner.c.identity_id],
                set_={
                    "identity_role": case(
                        (new_role, fields.identity_role), else_=owner.c.identity_role
                    ),
                    "identity_is_active": case(
                        (new_activity, fields.identity_is_active),
                        else_=owner.c.identity_is_active,
                    ),
                    "role_version": func.greatest(
                        owner.c.role_version, fields.role_version
                    ),
                    "activity_version": func.greatest(
                        owner.c.activity_version, fields.activity_version
                    ),
                },
                where=new_role | new_activity,
            )
        )

    async def apply_stock(self, event: InventorySnapshot) -> None:
        card = CatalogCardRow.__table__
        stmt = insert(CatalogCardRow).values(
            **_placeholder(event.product_id),
            available_stock=event.available,
            reserved_stock=event.reserved,
            inventory_projection_version=event.version,
        )
        fields = stmt.excluded
        await self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=[card.c.product_id],
                set_={
                    "available_stock": fields.available_stock,
                    "reserved_stock": fields.reserved_stock,
                    "inventory_projection_version": fields.inventory_projection_version,
                },
                where=(
                    card.c.tenant_id.is_(None)
                    & (
                        card.c.inventory_projection_version
                        < fields.inventory_projection_version
                    )
                ),
            )
        )

    async def apply_sale(
        self, product_id: UUID, quantity: int, sold_at: datetime, event_id: int
    ) -> None:
        card = CatalogCardRow.__table__
        sales = CatalogCardSaleRow.__table__
        forbidden = (
            select(card.c.product_id)
            .where(
                card.c.product_id == product_id,
                or_(
                    card.c.tenant_id.is_not(None),
                    card.c.legacy_order_cutoff >= event_id,
                ),
            )
            .exists()
        )
        claimed = (
            insert(CatalogCardSaleRow)
            .from_select(
                ["product_id", "order_event_id"],
                select(
                    literal(product_id),
                    literal(event_id, type_=sales.c.order_event_id.type),
                ).where(~forbidden),
            )
            .on_conflict_do_nothing()
            .returning(sales.c.product_id)
            .cte("claimed")
        )
        values = _placeholder(product_id)
        values.pop("product_id")
        values.update(
            total_sold_count=quantity,
            last_sold_at_utc=sold_at,
            order_projection_version=event_id,
        )
        stmt = insert(CatalogCardRow).from_select(
            ["product_id", *values],
            select(
                claimed.c.product_id,
                *(
                    value
                    if key == "created_at_utc"
                    else literal(value, type_=card.c[key].type)
                    for key, value in values.items()
                ),
            ),
        )
        fields = stmt.excluded
        await self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=[card.c.product_id],
                set_={
                    "total_sold_count": card.c.total_sold_count
                    + fields.total_sold_count,
                    "last_sold_at_utc": func.greatest(
                        card.c.last_sold_at_utc, fields.last_sold_at_utc
                    ),
                    "order_projection_version": func.greatest(
                        card.c.order_projection_version, fields.order_projection_version
                    ),
                },
                where=card.c.tenant_id.is_(None)
                & (card.c.legacy_order_cutoff < event_id),
            )
        )
