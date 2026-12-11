import uuid

from persistence_postgres.outbox.models import Base
from sqlalchemy import BigInteger, CheckConstraint, Integer
from sqlalchemy.dialects.postgresql import UUID, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column


class ProductStockRow(Base):
    __tablename__ = "catalog_product_stock"
    __table_args__ = (
        CheckConstraint(
            "available_stock >= 0 AND reserved_stock >= 0",
            name="ck_catalog_product_stock_nonnegative",
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    available_stock: Mapped[int] = mapped_column(Integer)
    reserved_stock: Mapped[int] = mapped_column(Integer)
    last_outbox_id: Mapped[int] = mapped_column(BigInteger)


async def project_stock_snapshot(
    session: AsyncSession,
    *,
    product_id: uuid.UUID,
    available_stock: int,
    reserved_stock: int,
    outbox_id: int,
) -> None:
    snapshot = insert(ProductStockRow).values(
        product_id=product_id,
        available_stock=available_stock,
        reserved_stock=reserved_stock,
        last_outbox_id=outbox_id,
    )
    await session.execute(
        snapshot.on_conflict_do_update(
            index_elements=[ProductStockRow.product_id],
            set_={
                "available_stock": snapshot.excluded.available_stock,
                "reserved_stock": snapshot.excluded.reserved_stock,
                "last_outbox_id": snapshot.excluded.last_outbox_id,
            },
            where=ProductStockRow.last_outbox_id < snapshot.excluded.last_outbox_id,
        )
    )
