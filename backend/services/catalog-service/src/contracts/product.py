"""Framework-independent контракты вывода для команд товаров catalog
(ADR 0002) — application-хендлеры возвращают их, HTTP только сериализует."""

import uuid
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class ProductView:
    id: uuid.UUID
    name: str
    description: str
    price: Decimal | float
    category: str
    user_id: uuid.UUID
    is_active: bool
    # Populated after the fact by list/search handlers (see
    # application.queries.attach_image_urls) — never set here, so a cached
    # search page (infrastructure/search/cache.py) never freezes in a
    # presigned URL that could outlive its expiry.
    image_url: str | None = None
