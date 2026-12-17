from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class CatalogProductCardView:
    id: UUID
    name: str
    description: str
    price: Decimal
    category: str
    owner_id: UUID
    owner_role: str
    is_active: bool
    available_stock: int
    is_in_stock: bool
    total_sold_count: int
    is_bestseller: bool
    last_sold_at_utc: datetime | None
    created_at_utc: datetime
    image_url: str | None = None
