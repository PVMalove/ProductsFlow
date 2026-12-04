import logging
import uuid

from kernel_domain.errors import Error

from core.application.errors import CatalogUnavailableError
from core.application.ports import CatalogQuotePort
from core.domain.entities.cart import Cart
from core.domain.entities.order import OrderLine
from core.domain.errors import CartErrors, OrderErrors

logger = logging.getLogger(__name__)
MAX_TOTAL_MINOR = (1 << 53) - 1


async def quote_lines(
    catalog: CatalogQuotePort, cart: Cart, bearer_token: str
) -> list[OrderLine]:
    items = [(line.product_id, line.quantity) for line in cart.lines]
    quotes = await catalog.get_quotes(items, bearer_token=bearer_token)
    if (
        quotes is None
        or [(line.product_id, line.quantity) for line in quotes] != items
        or any(line.unit_price_kopecks < 0 for line in quotes)
    ):
        logger.warning(
            "Catalog не вернул корректные котировки для %d позиций", len(items)
        )
        raise CatalogUnavailableError
    return [
        OrderLine(
            id=uuid.uuid4(),
            product_id=line.product_id,
            quantity=line.quantity,
            unit_price_kopecks=line.unit_price_kopecks,
        )
        for line in quotes
    ]


def total_minor(lines: list[OrderLine]) -> int:
    return sum(line.quantity * line.unit_price_kopecks for line in lines)


def cart_error(cart: Cart | None, expected_version: uuid.UUID) -> Error | None:
    if cart is None or cart.version != expected_version:
        return OrderErrors.cart_version_conflict()
    if not cart.lines:
        return OrderErrors.empty_cart()
    if cart.has_locked_lines():
        return CartErrors.line_locked()
    return None
