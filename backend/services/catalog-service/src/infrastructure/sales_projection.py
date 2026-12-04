import logging
from collections import Counter
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, Strict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.db.product_sales import project_order_sales

logger = logging.getLogger(__name__)


class SoldItem(BaseModel):
    product_id: UUID
    quantity: Annotated[int, Strict(), Field(gt=0, le=2_147_483_647)]


class CompletedOrder(BaseModel):
    order_id: UUID | None = None
    completed_at: AwareDatetime | None = None
    items: Annotated[list[SoldItem], Field(min_length=1)] | None = None


async def project_sales_body(
    sessions: async_sessionmaker[AsyncSession],
    body: bytes,
    *,
    wire_order_id: UUID | None = None,
) -> None:
    order = CompletedOrder.model_validate_json(body)
    order_id = order.order_id or wire_order_id
    if (
        order_id is None
        or not order_id.int
        or (wire_order_id is not None and order_id != wire_order_id)
    ):
        raise ValueError("Order completion has an invalid order ID")
    if order.items is None and order.completed_at is None:
        logger.warning(
            "Order completion has no sales data", extra={"order_id": str(order_id)}
        )
        return
    if order.items is None or order.completed_at is None:
        raise ValueError("Order completion requires sold items and completion time")
    quantities: Counter[UUID] = Counter()
    for item in order.items:
        quantities[item.product_id] += item.quantity
    async with sessions.begin() as session:
        await project_order_sales(
            session,
            order_id=order_id,
            completed_at=order.completed_at,
            quantities=quantities,
        )
