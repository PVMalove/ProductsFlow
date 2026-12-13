"""Schema shared with ProductsFlow.Catalog.ReadModel.Postgres."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Integer, Numeric, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class CardProjectionBase(DeclarativeBase):
    pass


class CatalogCardRow(CardProjectionBase):
    __tablename__ = "catalog_product_cards"

    product_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID | None]
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    price: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    category: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16))
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    image_s3_key: Mapped[str | None] = mapped_column(String(512))
    image_updated_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    owner_id: Mapped[UUID]
    owner_role: Mapped[str] = mapped_column(String(32))
    owner_is_active: Mapped[bool]
    available_stock: Mapped[int] = mapped_column(Integer, server_default="0")
    reserved_stock: Mapped[int] = mapped_column(Integer, server_default="0")
    total_sold_count: Mapped[int] = mapped_column(BigInteger, server_default="0")
    last_sold_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    catalog_search_revision: Mapped[int] = mapped_column(Integer, server_default="0")
    owner_projection_version: Mapped[int] = mapped_column(
        BigInteger, server_default="0"
    )
    inventory_projection_version: Mapped[int] = mapped_column(
        BigInteger, server_default="0"
    )
    order_projection_version: Mapped[int] = mapped_column(
        BigInteger, server_default="0"
    )
    legacy_order_cutoff: Mapped[int] = mapped_column(BigInteger, server_default="0")


class CatalogCardOwnerRow(CardProjectionBase):
    __tablename__ = "catalog_card_owners"

    identity_id: Mapped[UUID] = mapped_column(primary_key=True)
    identity_role: Mapped[str | None] = mapped_column(String(32))
    identity_is_active: Mapped[bool | None]
    role_version: Mapped[int] = mapped_column(BigInteger)
    activity_version: Mapped[int] = mapped_column(BigInteger)


class CatalogCardSaleRow(CardProjectionBase):
    __tablename__ = "catalog_card_sales_events"

    product_id: Mapped[UUID] = mapped_column(primary_key=True)
    order_event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
