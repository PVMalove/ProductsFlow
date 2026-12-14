import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from contracts.checkout_quote import CheckoutQuoteView
from core.application.errors import (
    CheckoutQuoteProductHiddenError,
    CheckoutQuoteProductInactiveError,
    CheckoutQuoteProductNotFoundError,
)
from core.application.views import checkout_quote_view
from core.domain.checkout_eligibility import evaluate_checkout_eligibility
from core.domain.entities.product import Product
from core.domain.errors import CatalogErrors

MAX_BATCH_ITEMS = 100


class InvalidCheckoutQuoteBatch(ValueError):
    pass


@dataclass(frozen=True)
class CheckoutQuoteItem:
    product_id: uuid.UUID
    quantity: int


@dataclass(frozen=True)
class CheckoutQuoteSnapshot:
    product: Product
    owner_active: bool
    unit_price_kopecks: int | None = None


class CheckoutQuoteSnapshotPort(Protocol):
    async def get_checkout_snapshots(
        self, product_ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, CheckoutQuoteSnapshot]: ...


class BatchCheckoutQuoteHandler:
    def __init__(self, repository: CheckoutQuoteSnapshotPort) -> None:
        self._repository = repository

    async def execute(
        self, items: Sequence[CheckoutQuoteItem]
    ) -> list[CheckoutQuoteView]:
        if not 1 <= len(items) <= MAX_BATCH_ITEMS:
            raise InvalidCheckoutQuoteBatch("invalid_batch_size")
        product_ids = [item.product_id for item in items]
        if any(product.int == 0 for product in product_ids) or (
            len(set(product_ids)) != len(items)
        ):
            raise InvalidCheckoutQuoteBatch("invalid_product_id")
        if any(item.quantity <= 0 for item in items):
            raise InvalidCheckoutQuoteBatch("invalid_quantity")

        snapshots = await self._repository.get_checkout_snapshots(product_ids)
        quotes: list[CheckoutQuoteView] = []
        for item in items:
            snapshot = snapshots.get(item.product_id)
            if snapshot is None:
                raise CheckoutQuoteProductNotFoundError
            error = evaluate_checkout_eligibility(
                snapshot.product, owner_is_active=snapshot.owner_active
            )
            if error is not None:
                if error.code == CatalogErrors.checkout_quote_hidden().code:
                    raise CheckoutQuoteProductHiddenError
                raise CheckoutQuoteProductInactiveError
            quotes.append(
                checkout_quote_view(
                    snapshot.product,
                    item.quantity,
                    unit_price_kopecks=snapshot.unit_price_kopecks,
                )
            )
        return quotes
