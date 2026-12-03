from typing import Annotated

from fastapi import Depends, Request

from core.application.commands import (
    AddCartLineCommandHandler,
    CancelOrderCommandHandler,
    CheckoutCommandHandler,
    RemoveCartLineCommandHandler,
    UpdateCartLineQuantityCommandHandler,
)
from core.application.ports import CatalogQuotePort
from core.application.queries import GetCartQueryHandler, GetOrderQueryHandler
from core.domain.repositories import CartRepository, OrderRepository
from core.domain.unit_of_work import (
    CartUnitOfWork,
    CheckoutUnitOfWork,
    OrderCancellationUnitOfWork,
)
from hosts.http_api.session import DbSessionDI
from infrastructure.clock import utc_now
from infrastructure.db.cart_repository import CartRepository as SqlCartRepository
from infrastructure.db.order_repository import OrderRepository as SqlOrderRepository
from infrastructure.db.unit_of_work import SqlOrderServiceUnitOfWork
from infrastructure.http.catalog_client import CatalogClient


def get_cart_uow(session: DbSessionDI) -> CartUnitOfWork:
    return SqlOrderServiceUnitOfWork(session)


CartUnitOfWorkDI = Annotated[CartUnitOfWork, Depends(get_cart_uow)]


def get_checkout_uow(session: DbSessionDI) -> CheckoutUnitOfWork:
    return SqlOrderServiceUnitOfWork(session)


CheckoutUnitOfWorkDI = Annotated[CheckoutUnitOfWork, Depends(get_checkout_uow)]


def get_catalog_client(request: Request) -> CatalogQuotePort:
    client: CatalogClient = request.app.state.catalog_client
    return client


CatalogClientDI = Annotated[CatalogQuotePort, Depends(get_catalog_client)]


def get_cart_repository(session: DbSessionDI) -> CartRepository:
    return SqlCartRepository(session)


CartRepositoryDI = Annotated[CartRepository, Depends(get_cart_repository)]


def get_add_cart_line_handler(uow: CartUnitOfWorkDI) -> AddCartLineCommandHandler:
    return AddCartLineCommandHandler(uow)


AddCartLineDI = Annotated[AddCartLineCommandHandler, Depends(get_add_cart_line_handler)]


def get_update_cart_line_quantity_handler(
    uow: CartUnitOfWorkDI,
) -> UpdateCartLineQuantityCommandHandler:
    return UpdateCartLineQuantityCommandHandler(uow)


UpdateCartLineQuantityDI = Annotated[
    UpdateCartLineQuantityCommandHandler,
    Depends(get_update_cart_line_quantity_handler),
]


def get_remove_cart_line_handler(uow: CartUnitOfWorkDI) -> RemoveCartLineCommandHandler:
    return RemoveCartLineCommandHandler(uow)


RemoveCartLineDI = Annotated[
    RemoveCartLineCommandHandler, Depends(get_remove_cart_line_handler)
]


def get_get_cart_handler(repository: CartRepositoryDI) -> GetCartQueryHandler:
    return GetCartQueryHandler(repository)


GetCartDI = Annotated[GetCartQueryHandler, Depends(get_get_cart_handler)]


def get_order_repository(session: DbSessionDI) -> OrderRepository:
    return SqlOrderRepository(session)


OrderRepositoryDI = Annotated[OrderRepository, Depends(get_order_repository)]


def get_get_order_handler(repository: OrderRepositoryDI) -> GetOrderQueryHandler:
    return GetOrderQueryHandler(repository)


GetOrderDI = Annotated[GetOrderQueryHandler, Depends(get_get_order_handler)]


def get_checkout_handler(
    uow: CheckoutUnitOfWorkDI, catalog: CatalogClientDI
) -> CheckoutCommandHandler:
    return CheckoutCommandHandler(uow, catalog, utc_now)


CheckoutDI = Annotated[CheckoutCommandHandler, Depends(get_checkout_handler)]


def get_order_cancellation_uow(session: DbSessionDI) -> OrderCancellationUnitOfWork:
    return SqlOrderServiceUnitOfWork(session)


OrderCancellationUnitOfWorkDI = Annotated[
    OrderCancellationUnitOfWork, Depends(get_order_cancellation_uow)
]


def get_cancel_order_handler(
    uow: OrderCancellationUnitOfWorkDI,
) -> CancelOrderCommandHandler:
    return CancelOrderCommandHandler(uow)


CancelOrderDI = Annotated[CancelOrderCommandHandler, Depends(get_cancel_order_handler)]


__all__ = [
    "AddCartLineDI",
    "CancelOrderDI",
    "CartRepositoryDI",
    "CartUnitOfWorkDI",
    "CatalogClientDI",
    "CheckoutDI",
    "CheckoutUnitOfWorkDI",
    "GetCartDI",
    "GetOrderDI",
    "OrderCancellationUnitOfWorkDI",
    "RemoveCartLineDI",
    "UpdateCartLineQuantityDI",
    "get_add_cart_line_handler",
    "get_cancel_order_handler",
    "get_cart_repository",
    "get_cart_uow",
    "get_catalog_client",
    "get_checkout_handler",
    "get_checkout_uow",
    "get_get_cart_handler",
    "get_get_order_handler",
    "get_order_cancellation_uow",
    "get_order_repository",
    "get_remove_cart_line_handler",
    "get_update_cart_line_quantity_handler",
]
