from typing import Annotated

from fastapi import Depends, Request

from core.application.commands import (
    ActivateProductCommandHandler,
    CreateProductCommandHandler,
    DeactivateProductCommandHandler,
    DeleteProductCommandHandler,
    DeleteProductImageCommandHandler,
    UpdateProductCommandHandler,
    UpsertProductImageCommandHandler,
)
from core.application.errors import ProductAccessDeniedError
from core.application.ports import (
    Actor,
    OwnerReadModel,
    ProductAuditReader,
    ProductSearchPort,
)
from core.application.ports import (
    IdentityGateway as ApplicationIdentityGateway,
)
from core.application.product_image_lifecycle import ProductImageLifecycle
from core.application.queries import (
    GetCheckoutQuoteQueryHandler,
    GetProductAuditQueryHandler,
    GetProductImageQueryHandler,
    GetProductQueryHandler,
    ListProductsQueryHandler,
    SearchProductsQueryHandler,
)
from core.domain.repositories import ProductRepository
from core.domain.unit_of_work import CatalogUnitOfWork
from hosts.http_api.auth import (
    AuthContext,
    IdentityGatewayDI,
    OptionalAuth,
    RequiredAuth,
)
from hosts.http_api.session import DbSessionDI
from infrastructure.db.audit import SqlProductAuditReader
from infrastructure.db.owner_read_model import (
    SqlOwnerReadModel,
)
from infrastructure.db.owner_read_model import (
    get_owner_read_model as load_owner_read_model,
)
from infrastructure.db.product_repository import (
    ProductRepository as SqlProductRepository,
)
from infrastructure.db.unit_of_work import SqlCatalogUnitOfWork
from infrastructure.identity_gateway import IdentityGatewayAdapter
from infrastructure.settings import settings
from infrastructure.storage import StorageDI


def get_product_repository(session: DbSessionDI) -> ProductRepository:
    return SqlProductRepository(session)


ProductRepositoryDI = Annotated[ProductRepository, Depends(get_product_repository)]


def get_catalog_uow(session: DbSessionDI) -> CatalogUnitOfWork:
    return SqlCatalogUnitOfWork(session)


CatalogUnitOfWorkDI = Annotated[CatalogUnitOfWork, Depends(get_catalog_uow)]


def get_owner_read_model(session: DbSessionDI) -> OwnerReadModel:
    return SqlOwnerReadModel(session)


OwnerReadModelDI = Annotated[OwnerReadModel, Depends(get_owner_read_model)]


async def require_writable_actor(
    auth: RequiredAuth, session: DbSessionDI
) -> AuthContext:
    owner = await load_owner_read_model(session, auth.user_id, for_write=True)
    if owner is not None and not owner.is_active:
        raise ProductAccessDeniedError
    return auth


WritableActor = Annotated[AuthContext, Depends(require_writable_actor)]


def get_product_audit_reader(session: DbSessionDI) -> ProductAuditReader:
    return SqlProductAuditReader(session)


ProductAuditReaderDI = Annotated[ProductAuditReader, Depends(get_product_audit_reader)]


def to_actor(auth: AuthContext) -> Actor:
    return Actor(user_id=auth.user_id, token=auth.token)


def get_application_identity_gateway(
    identity: IdentityGatewayDI,
) -> ApplicationIdentityGateway:
    return IdentityGatewayAdapter(identity)


ApplicationIdentityGatewayDI = Annotated[
    ApplicationIdentityGateway, Depends(get_application_identity_gateway)
]


def get_create_product_handler(
    uow: CatalogUnitOfWorkDI,
    session: DbSessionDI,
    identity: ApplicationIdentityGatewayDI,
) -> CreateProductCommandHandler:
    return CreateProductCommandHandler(
        uow, SqlOwnerReadModel(session, lock_for_write=True), identity
    )


CreateProductDI = Annotated[
    CreateProductCommandHandler, Depends(get_create_product_handler)
]


def get_list_products_handler(
    repository: ProductRepositoryDI,
    storage: StorageDI,
) -> ListProductsQueryHandler:
    return ListProductsQueryHandler(
        repository, storage, settings.minio_bucket_name_product
    )


ListProductsDI = Annotated[ListProductsQueryHandler, Depends(get_list_products_handler)]


def get_search_products_handler(
    request: Request,
    repository: ProductRepositoryDI,
    storage: StorageDI,
) -> SearchProductsQueryHandler:
    search: ProductSearchPort = request.app.state.product_search
    return SearchProductsQueryHandler(
        search, repository, storage, settings.minio_bucket_name_product
    )


SearchProductsDI = Annotated[
    SearchProductsQueryHandler, Depends(get_search_products_handler)
]


def get_product_handler(
    repository: ProductRepositoryDI,
    owner_read_model: OwnerReadModelDI,
    identity: ApplicationIdentityGatewayDI,
) -> GetProductQueryHandler:
    return GetProductQueryHandler(repository, owner_read_model, identity)


GetProductDI = Annotated[GetProductQueryHandler, Depends(get_product_handler)]


def get_checkout_quote_handler(
    repository: ProductRepositoryDI,
    owner_read_model: OwnerReadModelDI,
) -> GetCheckoutQuoteQueryHandler:
    return GetCheckoutQuoteQueryHandler(repository, owner_read_model)


GetCheckoutQuoteDI = Annotated[
    GetCheckoutQuoteQueryHandler, Depends(get_checkout_quote_handler)
]


def get_update_product_handler(
    uow: CatalogUnitOfWorkDI, identity: ApplicationIdentityGatewayDI
) -> UpdateProductCommandHandler:
    return UpdateProductCommandHandler(uow, identity)


UpdateProductDI = Annotated[
    UpdateProductCommandHandler, Depends(get_update_product_handler)
]


def get_activate_product_handler(
    uow: CatalogUnitOfWorkDI, identity: ApplicationIdentityGatewayDI
) -> ActivateProductCommandHandler:
    return ActivateProductCommandHandler(uow, identity)


ActivateProductDI = Annotated[
    ActivateProductCommandHandler, Depends(get_activate_product_handler)
]


def get_deactivate_product_handler(
    uow: CatalogUnitOfWorkDI, identity: ApplicationIdentityGatewayDI
) -> DeactivateProductCommandHandler:
    return DeactivateProductCommandHandler(uow, identity)


DeactivateProductDI = Annotated[
    DeactivateProductCommandHandler, Depends(get_deactivate_product_handler)
]


def get_delete_product_handler(
    uow: CatalogUnitOfWorkDI, identity: ApplicationIdentityGatewayDI
) -> DeleteProductCommandHandler:
    return DeleteProductCommandHandler(uow, identity)


DeleteProductDI = Annotated[
    DeleteProductCommandHandler, Depends(get_delete_product_handler)
]


def get_product_audit_handler(
    repository: ProductRepositoryDI,
    audit_reader: ProductAuditReaderDI,
    identity: ApplicationIdentityGatewayDI,
) -> GetProductAuditQueryHandler:
    return GetProductAuditQueryHandler(repository, audit_reader, identity)


GetProductAuditDI = Annotated[
    GetProductAuditQueryHandler, Depends(get_product_audit_handler)
]


def get_product_image_handler(
    repository: ProductRepositoryDI,
    owner_read_model: OwnerReadModelDI,
    identity: ApplicationIdentityGatewayDI,
    storage: StorageDI,
) -> GetProductImageQueryHandler:
    return GetProductImageQueryHandler(
        repository,
        owner_read_model,
        identity,
        storage,
        settings.minio_bucket_name_product,
    )


GetProductImageDI = Annotated[
    GetProductImageQueryHandler, Depends(get_product_image_handler)
]


def get_product_image_lifecycle(
    uow: CatalogUnitOfWorkDI,
    identity: ApplicationIdentityGatewayDI,
    storage: StorageDI,
) -> ProductImageLifecycle:
    return ProductImageLifecycle(
        uow, identity, storage, settings.minio_bucket_name_product
    )


ProductImageLifecycleDI = Annotated[
    ProductImageLifecycle, Depends(get_product_image_lifecycle)
]


def get_upsert_product_image_handler(
    images: ProductImageLifecycleDI,
) -> UpsertProductImageCommandHandler:
    return UpsertProductImageCommandHandler(images)


UpsertProductImageDI = Annotated[
    UpsertProductImageCommandHandler, Depends(get_upsert_product_image_handler)
]


def get_delete_product_image_handler(
    images: ProductImageLifecycleDI,
) -> DeleteProductImageCommandHandler:
    return DeleteProductImageCommandHandler(images)


DeleteProductImageDI = Annotated[
    DeleteProductImageCommandHandler, Depends(get_delete_product_image_handler)
]


__all__: list[str] = [
    "ActivateProductDI",
    "CreateProductDI",
    "DeactivateProductDI",
    "DeleteProductDI",
    "GetCheckoutQuoteDI",
    "GetProductAuditDI",
    "GetProductDI",
    "GetProductImageDI",
    "DeleteProductImageDI",
    "ApplicationIdentityGatewayDI",
    "CatalogUnitOfWorkDI",
    "IdentityGatewayDI",
    "ListProductsDI",
    "SearchProductsDI",
    "OptionalAuth",
    "RequiredAuth",
    "UpdateProductDI",
    "UpsertProductImageDI",
    "to_actor",
]
