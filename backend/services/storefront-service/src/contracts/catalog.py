import uuid

from pydantic import BaseModel, Field

MAX_MONEY_MINOR = 9_007_199_254_740_991


class Money(BaseModel):
    amount_minor: int = Field(ge=0, le=MAX_MONEY_MINOR)
    currency: str


class ProductSummary(BaseModel):
    product_id: uuid.UUID
    name: str
    category: str
    price: Money
    image_url: str | None


class CatalogItem(ProductSummary):
    in_stock: bool


class ProductDetails(CatalogItem):
    description: str
