from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemRoute, problem_response

from contracts.product import ProductView
from core.application.errors import ApplicationError
from core.application.queries import GetProductQuery
from hosts.http_api.dependencies import (
    CreateProductDI,
    GetProductDI,
    ListProductsDI,
    RequiredAuth,
    SearchProductsDI,
    to_actor,
)
from hosts.http_api.schemas import (
    ProductCreateRequest,
    ProductListRequest,
    ProductSearchRequest,
)


class CatalogProblemRoute(ProblemRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handle(request)
            except ApplicationError as error:
                return problem_response(
                    request, error.status_code, error.code, detail=error.message
                )

        return route


router = APIRouter(
    prefix="/api/v2/products", tags=["catalog"], route_class=CatalogProblemRoute
)
schema = APIRouter()


@dataclass(frozen=True)
class Products:
    items: list[ProductView]
    next_cursor: str | None


@router.get("")
async def list_products(
    request: Annotated[ProductListRequest, Depends()],
    handler: ListProductsDI,
) -> Products:
    page = unwrap_result(await handler.execute(request.to_query()))
    return Products(page.items, page.page_info.next_cursor)


@router.get("/search")
async def search_products(
    request: Annotated[ProductSearchRequest, Depends()],
    handler: SearchProductsDI,
) -> Products:
    page = unwrap_result(await handler.execute(request.to_query()))
    return Products(page.items, page.page_info.next_cursor)


@router.get("/{product_id}")
async def get_product(product_id: UUID, handler: GetProductDI) -> ProductView:
    return unwrap_result(await handler.execute(GetProductQuery(product_id, actor=None)))


@router.post("", status_code=201)
async def create_product(
    request: ProductCreateRequest,
    auth: RequiredAuth,
    handler: CreateProductDI,
    response: Response,
) -> ProductView:
    product = unwrap_result(
        await handler.execute(request.to_command(actor=to_actor(auth)))
    )
    response.headers["Location"] = f"/api/v2/products/{product.id}"
    return product


@schema.get("/api/v2/catalog/openapi.json", include_in_schema=False)
async def openapi_v2() -> dict[str, Any]:
    return get_openapi(
        title="ProductsFlow Catalog API", version="2", routes=router.routes
    )
