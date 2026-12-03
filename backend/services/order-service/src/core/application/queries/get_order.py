"""Читает текущее публичное состояние заказа для его владельца."""

import uuid
from dataclasses import dataclass

from kernel_domain.result import Result

from contracts.order import OrderView
from core.application.views import order_view
from core.domain.errors import OrderErrors
from core.domain.repositories import OrderRepository


@dataclass(frozen=True)
class GetOrderQuery:
    order_id: uuid.UUID
    user_id: uuid.UUID


class GetOrderQueryHandler:
    def __init__(self, repository: OrderRepository) -> None:
        self._repository = repository

    async def execute(self, query: GetOrderQuery) -> Result[OrderView]:
        order = await self._repository.get_by_id(query.order_id)
        if order is None or order.user_id != query.user_id:
            return Result[OrderView].fail(OrderErrors.order_not_found())
        return Result[OrderView].ok(order_view(order))
