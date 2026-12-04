import uuid

import grpc
from kernel_platform.grpc_contracts import catalog_quote_pb2 as messages
from kernel_platform.grpc_contracts import catalog_quote_pb2_grpc as services

from infrastructure.rpc.catalog_client import GrpcCatalogClient


class QuoteService:
    def __init__(self) -> None:
        self.batch_sizes: list[int] = []

    async def GetCheckoutQuote(self, request, context):
        raise AssertionError("Checkout should use the batch method")

    async def GetCheckoutQuotesBatch(
        self,
        request: messages.GetCheckoutQuotesBatchRequest,
        context: grpc.aio.ServicerContext,
    ) -> messages.GetCheckoutQuotesBatchReply:
        authorization = dict(context.invocation_metadata()).get("authorization")
        if authorization != "Bearer buyer-token":
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, "buyer token required")
        self.batch_sizes.append(len(request.items))
        return messages.GetCheckoutQuotesBatchReply(
            quotes=[
                messages.GetCheckoutQuoteReply(
                    product_id=item.product_id,
                    quantity=item.quantity,
                    unit_price_kopecks=1250,
                )
                for item in request.items
            ]
        )


async def test_grpc_client_chunks_large_carts_and_passes_buyer_identity() -> None:
    service = QuoteService()
    server = grpc.aio.server()
    services.add_CatalogQuoteServiceServicer_to_server(service, server)
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    cart = [(uuid.uuid4(), quantity) for quantity in range(1, 102)]

    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            client = GrpcCatalogClient(channel, timeout_seconds=5.0)
            quotes = await client.get_quotes(cart, bearer_token="buyer-token")
            assert quotes is not None
            assert [(quote.product_id, quote.quantity) for quote in quotes] == cart
            assert service.batch_sizes == [100, 1]
            assert all(quote.unit_price_kopecks == 1250 for quote in quotes)
            assert await client.get_quotes(cart, bearer_token="wrong") is None
    finally:
        await server.stop(grace=0)
