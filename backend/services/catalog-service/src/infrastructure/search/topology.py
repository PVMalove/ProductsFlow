from collections.abc import Mapping

from aio_pika.abc import AbstractChannel, AbstractQueue
from messaging_rabbitmq.topology import declare_topology

from core.application.owner_lifecycle import SEARCH_OWNER_EVENT_TYPES

SEARCH_EVENTS_QUEUE_NAME = "catalog.search-events"


async def declare_search_events_queue(
    channel: AbstractChannel,
    *,
    retry_stage_ttl_ms: Mapping[str, int] | None = None,
    queue_name: str = SEARCH_EVENTS_QUEUE_NAME,
) -> AbstractQueue:
    """Declare the search consumer's retry ladder and its DLQ.

    The shared consumer acknowledges a failed message after forwarding it to
    a bounded TTL retry stage.  Once the stages are exhausted, RabbitMQ sends
    it to ``catalog.search-events.dlq``; later valid deliveries continue on
    the main queue instead of being blocked by the poison message.
    """
    return await declare_topology(
        channel,
        service_name="catalog",
        queue_name=queue_name,
        routing_keys=("product.*.v2", *sorted(SEARCH_OWNER_EVENT_TYPES)),
        retry_stage_ttl_ms=retry_stage_ttl_ms,
    )
