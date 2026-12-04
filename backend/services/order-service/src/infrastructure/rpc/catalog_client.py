import uuid
from collections.abc import Sequence
from itertools import batched

import grpc
from kernel_platform.grpc_contracts import catalog_quote_pb2 as messages
from kernel_platform.grpc_contracts import catalog_quote_pb2_grpc as services

from core.application.ports import QuoteLine

MAX_BATCH_ITEMS = 100


class GrpcCatalogClient:
    def __init__(self, channel: grpc.aio.Channel, timeout_seconds: float) -> None:
        self._client = services.CatalogQuoteServiceStub(channel)
        self._timeout_seconds = timeout_seconds

    async def get_quotes(
        self, items: Sequence[tuple[uuid.UUID, int]], *, bearer_token: str
    ) -> list[QuoteLine] | None:
        quotes: list[QuoteLine] = []
        metadata = (("authorization", f"Bearer {bearer_token}"),)
        for chunk in batched(items, MAX_BATCH_ITEMS):
            request = messages.GetCheckoutQuotesBatchRequest(
                items=[
                    messages.GetCheckoutQuoteRequest(
                        product_id=str(product_id), quantity=quantity
                    )
                    for product_id, quantity in chunk
                ],
            )
            try:
                reply = await self._client.GetCheckoutQuotesBatch(
                    request, metadata=metadata, timeout=self._timeout_seconds
                )
                quotes.extend(
                    QuoteLine(
                        product_id=uuid.UUID(item.product_id),
                        unit_price_kopecks=item.unit_price_kopecks,
                        quantity=item.quantity,
                    )
                    for item in reply.quotes
                )
            except grpc.aio.AioRpcError, ValueError:
                return None
        return quotes
