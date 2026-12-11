import uuid
from collections.abc import Mapping
from datetime import datetime

from persistence_postgres.outbox.models import Base
from sqlalchemy import BigInteger, CheckConstraint, DateTime, func
from sqlalchemy.dialects.postgresql import UUID, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column


class AppliedSalesOrder(Base):
    __tablename__ = "catalog_applied_sales_orders"

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)


class ProductSalesRow(Base):
    __tablename__ = "catalog_product_sales"
    __table_args__ = (
        CheckConstraint(
            "total_sold > 0", name="ck_catalog_product_sales_total_positive"
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    total_sold: Mapped[int] = mapped_column(BigInteger)
    last_sold_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


async def project_order_sales(
    session: AsyncSession,
    *,
    order_id: uuid.UUID,
    completed_at: datetime,
    quantities: Mapping[uuid.UUID, int],
) -> None:
    """Применяет весь заказ один раз. Inbox и счётчики коммитятся вместе."""
    order = await session.scalar(
        insert(AppliedSalesOrder)
        .values(order_id=order_id)
        .on_conflict_do_nothing()
        .returning(AppliedSalesOrder.order_id)
    )
    if order is None:
        return

    # Одинаковый порядок блокировки товаров для конкурентных заказов.
    update = insert(ProductSalesRow).values(
        [
            {
                "product_id": product_id,
                "total_sold": quantities[product_id],
                "last_sold_at": completed_at,
            }
            for product_id in sorted(quantities)
        ]
    )
    await session.execute(
        update.on_conflict_do_update(
            index_elements=[ProductSalesRow.product_id],
            set_={
                "total_sold": ProductSalesRow.total_sold + update.excluded.total_sold,
                "last_sold_at": func.greatest(
                    ProductSalesRow.last_sold_at, update.excluded.last_sold_at
                ),
            },
        )
    )
