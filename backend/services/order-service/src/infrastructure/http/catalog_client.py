# ruff: noqa: E501
"""HTTP-клиент к авторитетному Catalog Checkout Quote (issue #372, D9) —
мирует `IdentityClient`'s форму (модульный `httpx.AsyncClient`, один
таймаут/retry конфигурацией самого клиента), не код: Quote — не auth.
Форвардит вызывающего собственный bearer-токен (finding 14) — Quote всегда
запрашивается от имени покупателя, не service-identity."""

import uuid
from collections.abc import Sequence

import httpx

from core.application.ports import QuoteLine, QuoteResult

DEFAULT_QUOTE_PATH_TEMPLATE = "/api/v1/products/{product_id}/quote"


class CatalogClient:
    def __init__(self, http_client: httpx.AsyncClient) -> None:
        self._http_client = http_client

    async def get_quote(
        self, product_id: uuid.UUID, quantity: int, *, bearer_token: str
    ) -> QuoteResult:
        """Единая классификация отказа (D9/Scope clarification #2): сетевая
        ошибка, timeout, 5xx (Catalog недоступен) и 4xx (товар
        удалён/скрыт/деактивирован) — все схлопываются в один
        `QuoteResult.unavailable()`, не различаемый на этом уровне."""
        try:
            response = await self._http_client.get(
                DEFAULT_QUOTE_PATH_TEMPLATE.format(product_id=product_id),
                params={"quantity": quantity},
                headers={"Authorization": f"Bearer {bearer_token}"},
            )
            response.raise_for_status()
            body = response.json()
            data = body.get("data", body)
            return QuoteResult.success(
                QuoteLine(
                    product_id=uuid.UUID(str(data["product_id"])),
                    unit_price_kopecks=int(data["unit_price_kopecks"]),
                    quantity=int(data["quantity"]),
                )
            )
        except httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError:
            return QuoteResult.unavailable()

    async def get_quotes(
        self, items: Sequence[tuple[uuid.UUID, int]], *, bearer_token: str
    ) -> list[QuoteLine] | None:
        quotes = []
        for product_id, quantity in items:
            result = await self.get_quote(
                product_id, quantity, bearer_token=bearer_token
            )
            if not result.ok or result.line is None:
                return None
            quotes.append(result.line)
        return quotes
