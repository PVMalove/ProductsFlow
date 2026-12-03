"""Проецирует агрегаты Order и Cart в публичные представления."""

from contracts.cart import CartLineView, CartView
from contracts.order import OrderLineView, OrderView
from core.domain.entities.cart import Cart
from core.domain.entities.cart_line import CartLine
from core.domain.entities.order import Order


def cart_line_view(line: CartLine) -> CartLineView:
    return CartLineView(
        id=line.id,
        product_id=line.product_id,
        quantity=line.quantity,
        added_at=line.added_at,
    )


def cart_view(cart: Cart) -> CartView:
    return CartView(lines=[cart_line_view(line) for line in cart.lines])


def order_view(order: Order) -> OrderView:
    return OrderView(
        id=order.id,
        status=order.status.value,
        failure_reason=order.failure_reason,
        lines=[
            OrderLineView(
                id=line.id,
                product_id=line.product_id,
                quantity=line.quantity,
                unit_price_kopecks=line.unit_price_kopecks,
            )
            for line in order.lines
        ],
        created_at=order.created_at,
    )
