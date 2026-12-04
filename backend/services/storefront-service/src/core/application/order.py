from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from contracts.catalog import Money
from contracts.order import Cart, CheckoutQuote, Order


@dataclass(frozen=True)
class CheckoutConfirmation:
    cart_version: UUID
    expected_total: Money
    idempotency_key: UUID
    payment_method_token: str = field(repr=False)


class OrderGateway(Protocol):
    async def get_cart(self, token: str) -> Cart: ...
    async def add_line(self, token: str, product_id: UUID, quantity: int) -> Cart: ...
    async def update_line(self, token: str, line_id: UUID, quantity: int) -> Cart: ...
    async def remove_line(self, token: str, line_id: UUID) -> None: ...
    async def quote(self, token: str, cart_version: UUID) -> CheckoutQuote: ...
    async def checkout(
        self, token: str, confirmation: CheckoutConfirmation
    ) -> tuple[Order, bool]: ...
    async def recover(self, token: str, key: UUID) -> Order: ...
    async def get_order(self, token: str, order_id: UUID) -> Order: ...
    async def cancel(self, token: str, order_id: UUID) -> Order: ...


class OrderFailure(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
