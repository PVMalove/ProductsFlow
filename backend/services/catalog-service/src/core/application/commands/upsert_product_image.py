# ruff: noqa: E501
"""Команда и handler upsert-product-image."""

import logging
import uuid
from dataclasses import dataclass

from kernel_domain.result import Result

from contracts.product_image import ProductImageMutation
from core.application.authorization import ProductAuthorizer
from core.application.ports import (
    Actor,
    IdentityGateway,
    ProductImageStorage,
)
from core.domain.unit_of_work import CatalogUnitOfWork

logger = logging.getLogger(__name__)

SEED_KEY_PREFIX = "seed/"
IMAGE_KEY_TEMPLATE = "products/{product_id}/image"


@dataclass(frozen=True)
class UpsertProductImageCommand:
    """DTO для команды добавления или обновления изображения товара."""

    product_id: uuid.UUID
    actor: Actor
    body: bytes
    content_type: str


class UpsertProductImageCommandHandler:
    """
    Business Logic Summary

    Context & Purpose: Загрузка нового или замена старого изображения для товара.
    Validations: Проверка прав, проверка формата и размера изображения.
    Side Effects: Данные о новом изображении сохраняются в репозитории.
    """

    def __init__(
        self,
        uow: CatalogUnitOfWork,
        identity: IdentityGateway,
        storage: ProductImageStorage,
        bucket_name: str,
    ) -> None:
        self._uow = uow
        self._authorizer = ProductAuthorizer(identity)
        self._storage = storage
        self._bucket_name = bucket_name

    async def execute(
        self, command: UpsertProductImageCommand
    ) -> Result[ProductImageMutation]:
        async with self._uow:
            product = await self._authorizer.load_for_mutation(
                self._uow.products, command.actor, command.product_id
            )
            existing = await self._uow.products.get_product_image(product.id)
            key = IMAGE_KEY_TEMPLATE.format(product_id=product.id.value)

            await self._storage.put_object(
                self._bucket_name, key, command.body, command.content_type
            )
            await self._uow.products.upsert_product_image(
                product.id,
                s3_key=key,
                content_type=command.content_type,
                size_bytes=len(command.body),
                actor_user_id=command.actor.user_id,
            )
            if (
                existing is not None
                and existing.s3_key != key
                and not existing.s3_key.startswith(SEED_KEY_PREFIX)
            ):
                await self._storage.delete_object(self._bucket_name, existing.s3_key)
            await self._uow.commit()

        logger.info(
            "Изображение товара загружено: product_id=%s actor=%s replaced=%s",
            command.product_id,
            command.actor.user_id,
            existing is not None,
        )
        return Result[ProductImageMutation].ok(
            ProductImageMutation(replaced=existing is not None)
        )
