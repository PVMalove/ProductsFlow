# ruff: noqa: E501
"""Query и handler get-product-image."""

import uuid
from dataclasses import dataclass

from kernel_domain.result import Result

from contracts.product_image import ProductImageView
from core.application.errors import ProductImageNotFoundError, ProductNotFoundError
from core.application.ports import (
    Actor,
    IdentityGateway,
    OwnerQueryPort,
    ProductImageStorage,
    ProductQueryPort,
)
from core.application.queries.get_product import GetProductQuery, GetProductQueryHandler
from core.domain.value_objects.product_id import ProductId


@dataclass(frozen=True)
class GetProductImageQuery:
    """DTO для запроса получения ссылки на изображение товара."""

    product_id: uuid.UUID
    actor: Actor | None


class GetProductImageQueryHandler:
    """
    Business Logic Summary

    Context & Purpose: Генерация временной ссылки (presigned URL) на скачивание/просмотр изображения товара.
    Validations: Делегируется GetProductQueryHandler для проверки видимости товара.
    Data Sourcing: Storage port генерирует ссылку.
    """

    def __init__(
        self,
        repository: ProductQueryPort,
        owner_read_model: OwnerQueryPort,
        identity: IdentityGateway,
        storage: ProductImageStorage,
        bucket_name: str,
    ) -> None:
        self._repository = repository
        self._product_reader = GetProductQueryHandler(
            repository, owner_read_model, identity
        )
        self._storage = storage
        self._bucket_name = bucket_name

    async def execute(self, query: GetProductImageQuery) -> Result[ProductImageView]:
        result = await self._product_reader.execute(
            GetProductQuery(product_id=query.product_id, actor=query.actor)
        )
        if result.is_err:
            raise ProductNotFoundError
        product = result.value
        image = await self._repository.get_product_image(ProductId.create(product.id))
        if image is None:
            raise ProductImageNotFoundError
        return Result[ProductImageView].ok(
            ProductImageView(
                image_url=await self._storage.build_presigned_url(
                    self._bucket_name, image.s3_key
                ),
                updated_at=image.updated_at,
            )
        )
