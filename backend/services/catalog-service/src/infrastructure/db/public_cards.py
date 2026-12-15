import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from core.application.public_cards import (
    CardCursor,
    CardPage,
    CardQuery,
    CardSort,
    PublicCard,
    encode_cursor,
)
from core.application.views import product_view
from infrastructure.db.entity_configurations.models import (
    ProductImageModel,
    ProductModel,
)
from infrastructure.db.owner_read_model import OwnerReadModelRow
from infrastructure.db.product_repository import _to_domain
from infrastructure.db.product_sales import ProductSalesRow
from infrastructure.db.product_stock import ProductStockRow


def _public_cards():
    return (
        select(ProductModel, ProductStockRow.available_stock, ProductImageModel.s3_key)
        .join(OwnerReadModelRow, OwnerReadModelRow.user_id == ProductModel.user_id)
        .outerjoin(
            ProductStockRow,
            and_(
                ProductStockRow.product_id == ProductModel.id,
                ProductModel.tenant_id.is_(None),
            ),
        )
        .outerjoin(ProductImageModel, ProductImageModel.product_id == ProductModel.id)
        .where(ProductModel.is_active.is_(True), OwnerReadModelRow.is_active.is_(True))
    )


def _card(
    product: ProductModel, available: int | None, image_s3_key: str | None
) -> PublicCard:
    return PublicCard(
        product_view(_to_domain(product)), (available or 0) > 0, image_s3_key
    )


class PublicCardRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_ids(
        self, product_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, PublicCard]:
        rows = await self._session.execute(
            _public_cards().where(ProductModel.id.in_(product_ids))
        )
        return {
            product.id: _card(product, available, key)
            for product, available, key in rows
        }

    async def list(self, query: CardQuery) -> CardPage:
        stmt = _public_cards()
        ordering: ColumnElement[datetime] | ColumnElement[int] | ColumnElement[Decimal]
        if query.sort is CardSort.POPULAR:
            stmt = stmt.outerjoin(
                ProductSalesRow,
                and_(
                    ProductSalesRow.product_id == ProductModel.id,
                    ProductModel.tenant_id.is_(None),
                ),
            )
            ordering = func.coalesce(ProductSalesRow.total_sold, 0)
        elif query.sort is CardSort.NEWEST:
            ordering = ProductModel.created_at.expression
        else:
            ordering = ProductModel.price.expression

        if query.category is not None:
            stmt = stmt.where(ProductModel.category == query.category)
        if query.min_price is not None:
            stmt = stmt.where(ProductModel.price >= query.min_price)
        if query.max_price is not None:
            stmt = stmt.where(ProductModel.price <= query.max_price)
        if query.only_in_stock:
            stmt = stmt.where(ProductStockRow.available_stock > 0)

        descending = query.sort is not CardSort.PRICE_ASC
        if query.after is not None:
            key = tuple_(ordering, ProductModel.id)
            after = tuple_(literal(query.after.value), literal(query.after.product_id))
            stmt = stmt.where(key < after if descending else key > after)
        sort = (
            (ordering.desc(), ProductModel.id.desc())
            if descending
            else (ordering.asc(), ProductModel.id.asc())
        )
        rows = (
            await self._session.execute(
                stmt.add_columns(ordering).order_by(*sort).limit(query.limit + 1)
            )
        ).all()
        page = rows[: query.limit]
        cursor = None
        if len(rows) > query.limit:
            product, _, _, value = page[-1]
            cursor = encode_cursor(CardCursor(product.id, value), query.sort)
        return CardPage(
            [_card(product, available, key) for product, available, key, _ in page],
            cursor,
        )
