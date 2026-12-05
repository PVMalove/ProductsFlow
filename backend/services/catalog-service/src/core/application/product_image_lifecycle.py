"""Координация метаданных, аудита и объекта картинки товара."""

import asyncio
import logging
from uuid import UUID

from core.application.authorization import ProductAuthorizer
from core.application.errors import ProductImageNotFoundError, ProductNotFoundError
from core.application.ports import Actor, IdentityGateway, ProductImageStorage
from core.domain.product_image import MAX_PRODUCT_IMAGE_BYTES, ProductImage
from core.domain.unit_of_work import CatalogUnitOfWork
from core.domain.value_objects.product_id import ProductId

logger = logging.getLogger(__name__)

IMAGE_KEY_TEMPLATE = "products/{product_id}/image"
SEED_KEY_PREFIX = "seed/"


class ProductImageLifecycle:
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
        self._bucket = bucket_name

    async def replace(
        self, product_id: UUID, actor: Actor, body: bytes, content_type: str
    ) -> bool:
        key = IMAGE_KEY_TEMPLATE.format(product_id=product_id)
        previous = None
        backup = None
        commit_started = False
        try:
            async with self._uow:
                id_ = await self._lock_authorized_product(product_id, actor)
                previous = await self._uow.products.get_product_image(id_)
                if previous is not None and previous.s3_key == key:
                    backup = await self._storage.read_object(
                        self._bucket, key, max_bytes=MAX_PRODUCT_IMAGE_BYTES
                    )
                await self._uow.products.upsert_product_image(
                    id_,
                    s3_key=key,
                    content_type=content_type,
                    size_bytes=len(body),
                    actor_user_id=actor.user_id,
                )
                try:
                    await self._storage.put_object(
                        self._bucket, key, body, content_type
                    )
                except Exception, asyncio.CancelledError:
                    await self._restore_object(key, previous, backup)
                    raise
                commit_started = True
                await self._uow.commit()
        except Exception, asyncio.CancelledError:
            if commit_started:
                await self._restore_if_unchanged(
                    ProductId.create(product_id), key, previous, backup
                )
            raise

        if previous is not None and previous.s3_key != key:
            await self._cleanup_unreferenced(id_, previous.s3_key)
        return previous is not None

    async def delete(self, product_id: UUID, actor: Actor) -> None:
        async with self._uow:
            id_ = await self._lock_authorized_product(product_id, actor)
            image = await self._uow.products.get_product_image(id_)
            if image is None:
                raise ProductImageNotFoundError
            await self._uow.products.delete_product_image(
                id_, actor_user_id=actor.user_id
            )
            await self._uow.commit()

        await self._cleanup_unreferenced(id_, image.s3_key)

    async def _lock_authorized_product(
        self, product_id: UUID, actor: Actor
    ) -> ProductId:
        product = await self._authorizer.load_for_mutation(
            self._uow.products, actor, product_id
        )
        if not await self._uow.products.lock_for_image_mutation(product.id):
            raise ProductNotFoundError
        return product.id

    async def _restore_if_unchanged(
        self,
        product_id: ProductId,
        key: str,
        previous: ProductImage | None,
        backup: bytes | None,
    ) -> None:
        try:
            async with self._uow:
                await self._uow.products.lock_for_image_mutation(product_id)
                current = await self._uow.products.get_product_image(product_id)
                if current != previous:
                    # Коммит мог пройти либо другой запрос уже изменил картинку.
                    return
                await self._restore_object(key, previous, backup)
        except Exception:
            logger.exception(
                "Не удалось восстановить картинку товара product_id=%s key=%s",
                product_id.value,
                key,
            )

    async def _restore_object(
        self, key: str, previous: ProductImage | None, backup: bytes | None
    ) -> None:
        try:
            if previous is not None and backup is not None:
                await self._storage.put_object(
                    self._bucket, key, backup, previous.content_type
                )
            else:
                await self._storage.delete_object(self._bucket, key)
        except Exception:
            logger.exception("Не удалось компенсировать запись картинки key=%s", key)

    async def _cleanup_unreferenced(self, product_id: ProductId, key: str) -> None:
        if key.startswith(SEED_KEY_PREFIX):
            return
        try:
            async with self._uow:
                await self._uow.products.lock_for_image_mutation(product_id)
                current = await self._uow.products.get_product_image(product_id)
                if current is None or current.s3_key != key:
                    await self._storage.delete_object(self._bucket, key)
        except Exception:
            logger.exception(
                "Не удалось удалить отвязанную картинку product_id=%s key=%s",
                product_id.value,
                key,
            )
