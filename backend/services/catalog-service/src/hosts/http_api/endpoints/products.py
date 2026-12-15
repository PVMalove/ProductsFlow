import uuid
from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, status
from kernel_domain.result import Result
from kernel_platform.http.envelope import ApiResponse
from kernel_platform.http.match import match_created, match_page, match_result
from kernel_platform.pagination import Page

from contracts.checkout_quote import CheckoutQuoteView
from contracts.product import ProductView
from core.application.commands import (
    ActivateProductCommand,
    ActivateProductCommandHandler,
    CreateProductCommand,
    CreateProductCommandHandler,
    DeactivateProductCommand,
    DeactivateProductCommandHandler,
    DeleteProductCommand,
    DeleteProductCommandHandler,
    UpdateProductCommand,
    UpdateProductCommandHandler,
)
from core.application.ports import ProductAuditEntry
from core.application.queries import (
    GetCheckoutQuoteQuery,
    GetCheckoutQuoteQueryHandler,
    GetProductAuditQuery,
    GetProductAuditQueryHandler,
    GetProductQuery,
    GetProductQueryHandler,
    ListProductsQuery,
    ListProductsQueryHandler,
    SearchProductsQuery,
    SearchProductsQueryHandler,
)
from core.container import Container
from hosts.http_api.auth import AuthContext, AuthDependencies, to_actor
from hosts.http_api.product_json import ProductResponse, ProductRoute
from hosts.http_api.schemas import (
    ProductActivateRequest,
    ProductAuditRequest,
    ProductCreateRequest,
    ProductDeactivateRequest,
    ProductDeleteRequest,
    ProductGetRequest,
    ProductListRequest,
    ProductQuoteRequest,
    ProductSearchRequest,
    ProductUpdateRequest,
)


def build_router(auth: AuthDependencies) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/products",
        tags=["products"],
        route_class=ProductRoute,
        default_response_class=ProductResponse,
    )

    @router.post(
        "",
        response_model=ApiResponse[ProductView],
        status_code=status.HTTP_201_CREATED,
    )
    @inject
    async def create_product(
        request: ProductCreateRequest,
        auth: Annotated[AuthContext, Depends(auth.required)],
        handler: Annotated[
            CreateProductCommandHandler, Depends(Provide[Container.create_product])
        ],
    ) -> ApiResponse[ProductView]:
        command: CreateProductCommand = request.to_command(actor=to_actor(auth))
        result: Result[ProductView] = await handler.execute(command)
        return match_created(result)

    @router.get("", response_model=ApiResponse[list[ProductView]])
    @inject
    async def list_products(
        request: Annotated[ProductListRequest, Depends()],
        handler: Annotated[
            ListProductsQueryHandler, Depends(Provide[Container.list_products])
        ],
    ) -> ApiResponse[list[ProductView]]:
        query: ListProductsQuery = request.to_query()
        result: Result[Page[ProductView]] = await handler.execute(query)
        return match_page(result)

    @router.get("/search", response_model=ApiResponse[list[ProductView]])
    @inject
    async def search_products(
        request: Annotated[ProductSearchRequest, Depends()],
        handler: Annotated[
            SearchProductsQueryHandler, Depends(Provide[Container.search_products])
        ],
    ) -> ApiResponse[list[ProductView]]:
        query: SearchProductsQuery = request.to_query()
        result: Result[Page[ProductView]] = await handler.execute(query)
        return match_page(result)

    @router.get("/{product_id}", response_model=ApiResponse[ProductView])
    @inject
    async def get_product(
        request: Annotated[ProductGetRequest, Depends()],
        auth: Annotated[AuthContext | None, Depends(auth.optional)],
        handler: Annotated[
            GetProductQueryHandler, Depends(Provide[Container.get_product])
        ],
    ) -> ApiResponse[ProductView]:
        query: GetProductQuery = request.to_query(
            actor=to_actor(auth) if auth is not None else None
        )
        result: Result[ProductView] = await handler.execute(query)
        return match_result(result)

    @router.patch("/{product_id}", response_model=ApiResponse[ProductView])
    @inject
    async def update_product(
        product_id: uuid.UUID,
        request: ProductUpdateRequest,
        auth: Annotated[AuthContext, Depends(auth.writable)],
        handler: Annotated[
            UpdateProductCommandHandler, Depends(Provide[Container.update_product])
        ],
    ) -> ApiResponse[ProductView]:
        command: UpdateProductCommand = request.to_command(
            product_id=product_id, actor=to_actor(auth)
        )
        result: Result[ProductView] = await handler.execute(command)
        return match_result(result)

    @router.patch("/{product_id}/activate", response_model=ApiResponse[ProductView])
    @inject
    async def activate_product(
        request: Annotated[ProductActivateRequest, Depends()],
        auth: Annotated[AuthContext, Depends(auth.writable)],
        handler: Annotated[
            ActivateProductCommandHandler, Depends(Provide[Container.activate_product])
        ],
    ) -> ApiResponse[ProductView]:
        command: ActivateProductCommand = request.to_command(actor=to_actor(auth))
        result: Result[ProductView] = await handler.execute(command)
        return match_result(result)

    @router.patch("/{product_id}/deactivate", response_model=ApiResponse[ProductView])
    @inject
    async def deactivate_product(
        request: Annotated[ProductDeactivateRequest, Depends()],
        auth: Annotated[AuthContext, Depends(auth.writable)],
        handler: Annotated[
            DeactivateProductCommandHandler,
            Depends(Provide[Container.deactivate_product]),
        ],
    ) -> ApiResponse[ProductView]:
        command: DeactivateProductCommand = request.to_command(actor=to_actor(auth))
        result: Result[ProductView] = await handler.execute(command)
        return match_result(result)

    @router.delete("/{product_id}", response_model=ApiResponse[None])
    @inject
    async def delete_product(
        request: Annotated[ProductDeleteRequest, Depends()],
        auth: Annotated[AuthContext, Depends(auth.writable)],
        handler: Annotated[
            DeleteProductCommandHandler, Depends(Provide[Container.delete_product])
        ],
    ) -> ApiResponse[None]:
        command: DeleteProductCommand = request.to_command(actor=to_actor(auth))
        result: Result[None] = await handler.execute(command)
        return match_result(result)

    @router.get(
        "/{product_id}/audit", response_model=ApiResponse[list[ProductAuditEntry]]
    )
    @inject
    async def get_product_audit(
        request: Annotated[ProductAuditRequest, Depends()],
        auth: Annotated[AuthContext, Depends(auth.required)],
        handler: Annotated[
            GetProductAuditQueryHandler, Depends(Provide[Container.get_audit])
        ],
    ) -> ApiResponse[list[ProductAuditEntry]]:
        query: GetProductAuditQuery = request.to_query(actor=to_actor(auth))
        result: Result[list[ProductAuditEntry]] = await handler.execute(query)
        return match_result(result)

    @router.get("/{product_id}/quote", response_model=ApiResponse[CheckoutQuoteView])
    @inject
    async def get_checkout_quote(
        request: Annotated[ProductQuoteRequest, Depends()],
        auth: Annotated[AuthContext, Depends(auth.required)],
        handler: Annotated[
            GetCheckoutQuoteQueryHandler, Depends(Provide[Container.get_quote])
        ],
    ) -> ApiResponse[CheckoutQuoteView]:
        query: GetCheckoutQuoteQuery = request.to_query(actor=to_actor(auth))
        result: Result[CheckoutQuoteView] = await handler.execute(query)
        return match_result(result)

    return router
