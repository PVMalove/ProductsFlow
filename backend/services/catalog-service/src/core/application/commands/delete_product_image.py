# ruff: noqa: E501
"""Команда и handler delete-product-image."""

import logging
import uuid
from dataclasses import dataclass

from kernel_domain.result import Result

from core.application.ports import Actor
from core.application.product_image_lifecycle import ProductImageLifecycle

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeleteProductImageCommand:
    """DTO для команды удаления изображения товара."""

    product_id: uuid.UUID
    actor: Actor


class DeleteProductImageCommandHandler:
    """Удаляет картинку и возвращает результат команды."""

    def __init__(self, images: ProductImageLifecycle) -> None:
        self._images = images

    async def execute(self, command: DeleteProductImageCommand) -> Result[None]:
        await self._images.delete(command.product_id, command.actor)
        logger.info(
            "Изображение товара удалено: product_id=%s actor=%s",
            command.product_id,
            command.actor.user_id,
        )
        return Result[None].ok(None)
