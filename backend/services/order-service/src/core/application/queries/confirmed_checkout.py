from uuid import UUID

from kernel_domain.result import Result

from contracts.order import OrderView
from core.application.commands.checkout import quote_lines
from core.application.commands.confirmed_checkout import (
    MAX_TOTAL_MINOR,
    cart_error,
    total_minor,
)
from core.application.ports import CatalogQuotePort
from core.application.views import order_view
from core.domain.errors import OrderErrors
from core.domain.unit_of_work import CheckoutUnitOfWork


async def checkout_quote(
    uow: CheckoutUnitOfWork,
    catalog: CatalogQuotePort,
    *,
    user_id: UUID,
    version: UUID,
    bearer_token: str,
) -> Result[int]:
    async with uow:
        cart = await uow.carts.get_for_user(user_id)
        error = cart_error(cart, version)
        if error:
            return Result[int].fail(error)
    assert cart is not None
    amount = total_minor(await quote_lines(catalog, cart, bearer_token))
    if not 0 < amount <= MAX_TOTAL_MINOR:
        return Result[int].fail(OrderErrors.invalid_checkout_total())
    return Result[int].ok(amount)


async def checkout_result(
    uow: CheckoutUnitOfWork, user_id: UUID, idempotency_key: UUID
) -> Result[OrderView]:
    async with uow:
        record = await uow.idempotency_keys.get(user_id, str(idempotency_key))
        if record is not None and record.request_fingerprint.startswith("v2:"):
            order = await uow.orders.get_by_id(record.order_id)
            if order is not None and order.user_id == user_id:
                return Result[OrderView].ok(order_view(order))
    return Result[OrderView].fail(OrderErrors.order_not_found())
