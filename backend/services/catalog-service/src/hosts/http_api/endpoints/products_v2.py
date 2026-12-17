from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Request, Response
from fastapi.openapi.utils import get_openapi
from kernel_platform.http.match import unwrap_result
from kernel_platform.http.problem_details import ProblemRoute, problem_response

from contracts.product import ProductView
from core.application.commands import CreateProductCommandHandler
from core.application.errors import ApplicationError
from core.application.queries import (
    GetProductQuery,
    GetProductQueryHandler,
    ListProductsQueryHandler,
    SearchProductsQueryHandler,
)
from core.container import Container
from hosts.http_api.auth import AuthContext, AuthDependencies, to_actor
from hosts.http_api.product_json import ProductResponse, ProductRoute
from hosts.http_api.schemas import (
    ProductCreateRequest,
    ProductListRequest,
    ProductSearchRequest,
)


class CatalogProblemRoute(ProblemRoute, ProductRoute):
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


@dataclass(frozen=True)
class Products:
    items: list[ProductView]
    next_cursor: str | None


def build_router(auth: AuthDependencies) -> tuple[APIRouter, APIRouter]:
    router = APIRouter(
        prefix="/api/v2/products",
        tags=["catalog"],
        route_class=CatalogProblemRoute,
        default_response_class=ProductResponse,
    )
    schema = APIRouter()

    @router.get("")
    @inject
    async def list_products(
        request: Annotated[ProductListRequest, Depends()],
        handler: Annotated[
            ListProductsQueryHandler, Depends(Provide[Container.list_products])
        ],
    ) -> Products:
        page = unwrap_result(await handler.execute(request.to_query()))
        return Products(page.items, page.page_info.next_cursor)

    @router.get("/search")
    @inject
    async def search_products(
        request: Annotated[ProductSearchRequest, Depends()],
        handler: Annotated[
            SearchProductsQueryHandler, Depends(Provide[Container.search_products])
        ],
    ) -> Products:
        page = unwrap_result(await handler.execute(request.to_query()))
        return Products(page.items, page.page_info.next_cursor)

    @router.get("/{product_id}")
    @inject
    async def get_product(
        product_id: UUID,
        handler: Annotated[
            GetProductQueryHandler, Depends(Provide[Container.get_product])
        ],
    ) -> ProductView:
        return unwrap_result(
            await handler.execute(GetProductQuery(product_id, actor=None))
        )

    @router.post("", status_code=201)
    @inject
    async def create_product(
        request: ProductCreateRequest,
        auth: Annotated[AuthContext, Depends(auth.required)],
        handler: Annotated[
            CreateProductCommandHandler, Depends(Provide[Container.create_product])
        ],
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

    return router, schema
