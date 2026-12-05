"""Публичный command-side интерфейс для application use case'ов catalog."""

from core.application.commands.activate_product import (
    ActivateProductCommand,
    ActivateProductCommandHandler,
)
from core.application.commands.create_product import (
    CreateProductCommand,
    CreateProductCommandHandler,
)
from core.application.commands.deactivate_product import (
    DeactivateProductCommand,
    DeactivateProductCommandHandler,
)
from core.application.commands.delete_product import (
    DeleteProductCommand,
    DeleteProductCommandHandler,
)
from core.application.commands.delete_product_image import (
    DeleteProductImageCommand,
    DeleteProductImageCommandHandler,
)
from core.application.commands.update_product import (
    UpdateProductCommand,
    UpdateProductCommandHandler,
)
from core.application.commands.upsert_product_image import (
    UpsertProductImageCommand,
    UpsertProductImageCommandHandler,
)
from core.application.product_image_lifecycle import IMAGE_KEY_TEMPLATE, SEED_KEY_PREFIX

__all__ = [
    "ActivateProductCommand",
    "ActivateProductCommandHandler",
    "CreateProductCommand",
    "CreateProductCommandHandler",
    "DeactivateProductCommand",
    "DeactivateProductCommandHandler",
    "DeleteProductCommand",
    "DeleteProductCommandHandler",
    "DeleteProductImageCommand",
    "DeleteProductImageCommandHandler",
    "IMAGE_KEY_TEMPLATE",
    "SEED_KEY_PREFIX",
    "UpdateProductCommand",
    "UpdateProductCommandHandler",
    "UpsertProductImageCommand",
    "UpsertProductImageCommandHandler",
]
