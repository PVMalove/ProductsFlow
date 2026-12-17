"""Public Catalog card queries. Sign images after releasing the read session."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Protocol
from uuid import UUID

from contracts.product_card import CatalogProductCardView
from core.application.public_cards import CardQuery

type CardRecord = tuple[CatalogProductCardView, str | None]


class CardDetailsReader(Protocol):
    async def details(self, product_id: UUID) -> CardRecord | None: ...
    async def details_page(
        self, query: CardQuery
    ) -> tuple[list[CardRecord], str | None]: ...


class CatalogCardQueries:
    def __init__(
        self, reader: CardDetailsReader, sign: Callable[[str], Awaitable[str]]
    ) -> None:
        self._reader = reader
        self._sign = sign

    async def _view(self, record: CardRecord) -> CatalogProductCardView:
        card, key = record
        return replace(card, image_url=await self._sign(key)) if key else card

    async def get(self, product_id: UUID) -> CatalogProductCardView | None:
        record = await self._reader.details(product_id)
        return None if record is None else await self._view(record)

    async def page(
        self, query: CardQuery
    ) -> tuple[list[CatalogProductCardView], str | None]:
        rows, token = await self._reader.details_page(query)
        return [await self._view(row) for row in rows], token
