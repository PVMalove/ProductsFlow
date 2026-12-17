"""Read the materialized PostgreSQL cards without querying the write database."""

import builtins
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ColumnElement, Select, func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from contracts.product import ProductView
from contracts.product_card import CatalogProductCardView
from core.application.card_queries import CardRecord
from core.application.cursor_encoding import utc_cursor_datetime
from core.application.public_cards import (
    CardCursor,
    CardPage,
    CardQuery,
    CardSort,
    PublicCard,
    encode_cursor,
)
from core.application.tenant_scope import bind_catalog_tenant, get_catalog_tenant
from infrastructure.read_model.models import CatalogCardOwnerRow, CatalogCardRow
from infrastructure.read_model.routing import CardShardRouter

# Avoid fetching projector versions, tenant internals and unused stock fields.
# Fail on accidental lazy access instead of issuing a query for each card.
_CARD_FIELDS = load_only(
    CatalogCardRow.product_id,
    CatalogCardRow.name,
    CatalogCardRow.description,
    CatalogCardRow.price,
    CatalogCardRow.category,
    CatalogCardRow.owner_id,
    CatalogCardRow.available_stock,
    CatalogCardRow.total_sold_count,
    CatalogCardRow.created_at_utc,
    CatalogCardRow.last_sold_at_utc,
    CatalogCardRow.image_s3_key,
    raiseload=True,
)
_ROLE = func.coalesce(CatalogCardOwnerRow.identity_role, CatalogCardRow.owner_role)


def _public_cards() -> Select[tuple[CatalogCardRow]]:
    tenant = get_catalog_tenant()
    tenant_filter = (
        CatalogCardRow.tenant_id.is_(None)
        if tenant is None
        else CatalogCardRow.tenant_id == tenant
    )
    return (
        select(CatalogCardRow)
        .options(_CARD_FIELDS)
        .outerjoin(
            CatalogCardOwnerRow,
            CatalogCardOwnerRow.identity_id == CatalogCardRow.owner_id,
        )
        .where(
            CatalogCardRow.status == "active",
            func.coalesce(
                CatalogCardOwnerRow.identity_is_active, CatalogCardRow.owner_is_active
            ).is_(True),
            tenant_filter,
        )
    )


def _card(row: CatalogCardRow) -> PublicCard:
    return PublicCard(
        ProductView(
            id=row.product_id,
            name=row.name,
            description=row.description,
            price=float(row.price),
            category=row.category,
            user_id=row.owner_id,
            is_active=True,
        ),
        in_stock=row.available_stock > 0,
        image_s3_key=row.image_s3_key,
    )


class PostgresCardReader:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_ids(self, product_ids: Sequence[UUID]) -> dict[UUID, PublicCard]:
        rows = await self._session.scalars(
            _public_cards().where(CatalogCardRow.product_id.in_(product_ids))
        )
        return {row.product_id: _card(row) for row in rows}

    async def list(self, query: CardQuery) -> CardPage:
        rows, cursor = await self._page(query)
        return CardPage([_card(row) for row, _ in rows], cursor)

    async def _page(
        self, query: CardQuery
    ) -> tuple[builtins.list[tuple[CatalogCardRow, str]], str | None]:
        stmt = _public_cards()
        if query.category is not None:
            stmt = stmt.where(CatalogCardRow.category == query.category)
        if query.min_price is not None:
            stmt = stmt.where(CatalogCardRow.price >= Decimal(str(query.min_price)))
        if query.max_price is not None:
            stmt = stmt.where(CatalogCardRow.price <= Decimal(str(query.max_price)))
        if query.only_in_stock:
            stmt = stmt.where(CatalogCardRow.available_stock > 0)

        ordering: ColumnElement[datetime] | ColumnElement[int] | ColumnElement[Decimal]
        if query.sort is CardSort.NEWEST:
            ordering = CatalogCardRow.created_at_utc.expression
        elif query.sort is CardSort.POPULAR:
            ordering = CatalogCardRow.total_sold_count.expression
        else:
            ordering = CatalogCardRow.price.expression

        descending = query.sort is not CardSort.PRICE_ASC
        if query.after is not None:
            value: datetime | int | Decimal
            if isinstance(query.after.value, datetime):
                value = utc_cursor_datetime(query.after.value).replace(tzinfo=UTC)
            elif query.sort is CardSort.POPULAR:
                value = int(query.after.value)
            else:
                value = Decimal(str(query.after.value))
            current = tuple_(ordering, CatalogCardRow.product_id)
            after = tuple_(
                literal(value, type_=ordering.type), literal(query.after.product_id)
            )
            stmt = stmt.where(current < after if descending else current > after)
        order = (
            (ordering.desc(), CatalogCardRow.product_id.desc())
            if descending
            else (ordering.asc(), CatalogCardRow.product_id.asc())
        )
        rows = (
            await self._session.execute(
                stmt.add_columns(_ROLE).order_by(*order).limit(query.limit + 1)
            )
        ).all()
        page = rows[: query.limit]
        cursor = None
        if len(rows) > query.limit:
            last, _ = page[-1]
            selected_value = (
                last.created_at_utc
                if query.sort is CardSort.NEWEST
                else last.total_sold_count
                if query.sort is CardSort.POPULAR
                else last.price
            )
            cursor = encode_cursor(
                CardCursor(last.product_id, selected_value), query.sort
            )
        return [(row, role) for row, role in page], cursor

    async def details(
        self, product_id: UUID
    ) -> tuple[CatalogProductCardView, str | None] | None:
        row = (
            await self._session.execute(
                _public_cards()
                .add_columns(_ROLE)
                .where(CatalogCardRow.product_id == product_id)
            )
        ).one_or_none()
        return None if row is None else _details(row[0], row[1])

    async def details_page(
        self, query: CardQuery
    ) -> tuple[builtins.list[tuple[CatalogProductCardView, str | None]], str | None]:
        rows, cursor = await self._page(query)
        return [_details(row, role) for row, role in rows], cursor


def _details(
    row: CatalogCardRow, role: str
) -> tuple[CatalogProductCardView, str | None]:
    return CatalogProductCardView(
        id=row.product_id,
        name=row.name,
        description=row.description,
        price=row.price,
        category=row.category,
        owner_id=row.owner_id,
        owner_role=role,
        is_active=True,
        available_stock=row.available_stock,
        is_in_stock=row.available_stock > 0,
        total_sold_count=row.total_sold_count,
        is_bestseller=row.total_sold_count >= 10,
        last_sold_at_utc=row.last_sold_at_utc,
        created_at_utc=row.created_at_utc,
    ), row.image_s3_key


class RoutedCardReader:
    def __init__(self, router: CardShardRouter, tenant: UUID | None) -> None:
        self._router = router
        self._tenant = tenant

    async def get_by_ids(self, product_ids: Sequence[UUID]) -> dict[UUID, PublicCard]:
        with bind_catalog_tenant(self._tenant):
            async with self._router.read(self._tenant) as session:
                return await PostgresCardReader(session).get_by_ids(product_ids)

    async def list(self, query: CardQuery) -> CardPage:
        with bind_catalog_tenant(self._tenant):
            async with self._router.read(self._tenant) as session:
                return await PostgresCardReader(session).list(query)

    async def details(self, product_id: UUID) -> CardRecord | None:
        with bind_catalog_tenant(self._tenant):
            async with self._router.read(self._tenant) as session:
                return await PostgresCardReader(session).details(product_id)

    async def details_page(
        self, query: CardQuery
    ) -> tuple[builtins.list[CardRecord], str | None]:
        with bind_catalog_tenant(self._tenant):
            async with self._router.read(self._tenant) as session:
                return await PostgresCardReader(session).details_page(query)
