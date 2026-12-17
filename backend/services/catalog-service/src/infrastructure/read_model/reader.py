"""Read the materialized PostgreSQL cards without querying the write database."""

import builtins
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any, NamedTuple
from uuid import UUID

from sqlalchemy import Select, bindparam, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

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


class _Card(NamedTuple):
    product_id: UUID
    name: str
    description: str
    price: Decimal
    category: str
    owner_id: UUID
    available_stock: int
    total_sold_count: int
    created_at_utc: datetime
    last_sold_at_utc: datetime | None
    image_s3_key: str | None
    owner_role: str


_cards = CatalogCardRow.__table__
_owners = CatalogCardOwnerRow.__table__
_c = _cards.c
_o = _owners.c


def _scope() -> dict[str, object]:
    tenant = get_catalog_tenant()
    return {} if tenant is None else {"tenant": tenant}


@lru_cache(maxsize=2)
def _public_cards(scoped: bool) -> Select[Any]:
    # Only statement structure is cached. Each execution supplies its own tenant.
    fields = [
        func.coalesce(_o.identity_role, _c.owner_role).label(name)
        if name == "owner_role"
        else _c[name]
        for name in _Card._fields
    ]
    return (
        select(*fields)
        .select_from(_cards.outerjoin(_owners, _o.identity_id == _c.owner_id))
        .where(
            _c.status == "active",
            func.coalesce(_o.identity_is_active, _c.owner_is_active).is_(True),
            _c.tenant_id == bindparam("tenant") if scoped else _c.tenant_id.is_(None),
        )
    )


@lru_cache(maxsize=2)
def _by_ids(scoped: bool) -> Select[Any]:
    return _public_cards(scoped).where(
        _c.product_id.in_(bindparam("ids", expanding=True))
    )


@lru_cache(maxsize=128)
def _page_statement(
    sort: CardSort, in_stock: bool, keys: frozenset[str]
) -> Select[Any]:
    stmt = _public_cards("tenant" in keys)
    if "category" in keys:
        stmt = stmt.where(_c.category == bindparam("category"))
    if "min_price" in keys:
        stmt = stmt.where(_c.price >= bindparam("min_price"))
    if "max_price" in keys:
        stmt = stmt.where(_c.price <= bindparam("max_price"))
    if in_stock:
        stmt = stmt.where(_c.available_stock > 0)

    ordering = _c[_sort_field(sort)]
    descending = sort is not CardSort.PRICE_ASC
    if "after" in keys:
        current = tuple_(ordering, _c.product_id)
        after = tuple_(
            bindparam("after", type_=ordering.type),
            bindparam("after_id", type_=_c.product_id.type),
        )
        stmt = stmt.where(current < after if descending else current > after)
    order = (
        (ordering.desc(), _c.product_id.desc())
        if descending
        else (ordering.asc(), _c.product_id.asc())
    )
    return stmt.order_by(*order).limit(bindparam("page_size"))


def _sort_field(sort: CardSort) -> str:
    if sort is CardSort.NEWEST:
        return "created_at_utc"
    if sort is CardSort.POPULAR:
        return "total_sold_count"
    return "price"


def _card(row: _Card) -> PublicCard:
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
        params = _scope()
        rows = await self._session.execute(
            _by_ids(bool(params)), {**params, "ids": product_ids}
        )
        return {row.product_id: _card(row) for row in map(_Card._make, rows)}

    async def list(self, query: CardQuery) -> CardPage:
        rows, cursor = await self._page(query)
        return CardPage([_card(row) for row in rows], cursor)

    async def _page(self, query: CardQuery) -> tuple[builtins.list[_Card], str | None]:
        params = _scope()
        if query.category is not None:
            params["category"] = query.category
        if query.min_price is not None:
            params["min_price"] = Decimal(str(query.min_price))
        if query.max_price is not None:
            params["max_price"] = Decimal(str(query.max_price))
        if query.after is not None:
            value = query.after.value
            if isinstance(value, datetime):
                params["after"] = utc_cursor_datetime(value).replace(tzinfo=UTC)
            elif query.sort is CardSort.POPULAR:
                params["after"] = int(value)
            else:
                params["after"] = Decimal(str(value))
            params["after_id"] = query.after.product_id
        stmt = _page_statement(query.sort, query.only_in_stock, frozenset(params))
        params["page_size"] = query.limit + 1
        rows = (await self._session.execute(stmt, params)).all()
        page = [_Card._make(row) for row in rows[: query.limit]]
        cursor = None
        if len(rows) > query.limit:
            last = page[-1]
            cursor = encode_cursor(
                CardCursor(last.product_id, getattr(last, _sort_field(query.sort))),
                query.sort,
            )
        return page, cursor

    async def details(self, product_id: UUID) -> CardRecord | None:
        params = _scope()
        row = (
            await self._session.execute(
                _by_ids(bool(params)), {**params, "ids": [product_id]}
            )
        ).one_or_none()
        return None if row is None else _details(_Card._make(row))

    async def details_page(
        self, query: CardQuery
    ) -> tuple[builtins.list[CardRecord], str | None]:
        rows, cursor = await self._page(query)
        return [_details(row) for row in rows], cursor


def _details(row: _Card) -> CardRecord:
    return CatalogProductCardView(
        id=row.product_id,
        name=row.name,
        description=row.description,
        price=row.price,
        category=row.category,
        owner_id=row.owner_id,
        owner_role=row.owner_role,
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
