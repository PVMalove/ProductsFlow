import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ProductSearchSnapshot:
    """The self-contained state of a Product projected into public search."""

    product_id: uuid.UUID
    user_id: uuid.UUID
    name: str
    description: str
    category: str
    price: float
    is_active: bool
    search_revision: int
    created_at: datetime
    tenant_id: uuid.UUID | None = None
    owner_version: int = 0


@dataclass(frozen=True)
class ProductSearchTombstone:
    """The minimum state required to remove a Product from search safely."""

    product_id: uuid.UUID
    user_id: uuid.UUID
    search_revision: int
    tenant_id: uuid.UUID | None = None
