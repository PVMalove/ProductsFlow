# ruff: noqa: E501
"""Команда и handler upsert-product-image."""

import logging
import uuid
from dataclasses import dataclass

from kernel_domain.result import Result

from contracts.product_image import ProductImageMutation
from core.application.ports import Actor
from core.application.product_image_lifecycle import ProductImageLifecycle

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UpsertProductImageCommand:
    """DTO для команды добавления или обновления изображения товара."""

    product_id: uuid.UUID
    actor: Actor
    body: bytes
    content_type: str


class UpsertProductImageCommandHandler:
    """Возвращает признак замены для HTTP 200 или 201."""

    def __init__(self, images: ProductImageLifecycle) -> None:
        self._images = images

    async def execute(
        self, command: UpsertProductImageCommand
    ) -> Result[ProductImageMutation]:
        replaced = await self._images.replace(
            command.product_id, command.actor, command.body, command.content_type
        )

        logger.info(
            "Изображение товара загружено: product_id=%s actor=%s replaced=%s",
            command.product_id,
            command.actor.user_id,
            replaced,
        )
        return Result[ProductImageMutation].ok(ProductImageMutation(replaced=replaced))
