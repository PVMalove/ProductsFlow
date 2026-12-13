"""Route four RabbitMQ event streams into the isolated Catalog read database."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from aio_pika import connect_robust
from aio_pika.abc import AbstractIncomingMessage
from messaging_kafka.outbox import ORDER_COMPLETED
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.topology import declare_topology
from observability.formatters import configure_logging
from observability_core.tracing import configure_tracing
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.owner_lifecycle import OWNER_EVENT_TYPES, parse_owner_lifecycle
from infrastructure.db.engine import build_engine
from infrastructure.read_model.events import (
    CatalogProductEvent,
    CatalogSnapshot,
    ImageMetadata,
    InventorySnapshot,
    OrderSale,
    decode_event,
    message_version,
)
from infrastructure.read_model.models import (
    CatalogCardOwnerRow,
    CatalogCardRow,
    CatalogCardSaleRow,
)
from infrastructure.read_model.projector import PostgresCardProjector
from infrastructure.settings import Settings, settings

logger = logging.getLogger(__name__)
QUEUE_NAME = "catalog.read-model-events"
ROUTING_KEYS = ("product.*.v2", "user.*.v1", "inventory.*.v1", ORDER_COMPLETED)
_CATALOG_SNAPSHOTS = {
    "product.created.v2",
    "product.updated.v2",
    "product.activated.v2",
    "product.deactivated.v2",
}
_STOCK_UPDATED = "inventory.stock_updated.v1"
_RESERVATION_EVENTS = {"inventory.reserved.v1", "inventory.released.v1"}


def build_card_projector_handler(
    sessions: async_sessionmaker[AsyncSession],
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def handle(message: AbstractIncomingMessage) -> None:
        event_type = message.type or message.routing_key
        payload = decode_event(message.body)

        try:
            async with sessions.begin() as session:
                projector = PostgresCardProjector(session)
                if event_type in _CATALOG_SNAPSHOTS:
                    snapshot = CatalogSnapshot.model_validate(payload)
                    if event_type in {"product.activated.v2", "product.deactivated.v2"}:
                        snapshot = snapshot.model_copy(
                            update={"is_active": event_type == "product.activated.v2"}
                        )
                    await projector.apply_catalog(snapshot)
                elif event_type == "product.deleted.v2":
                    await projector.apply_catalog(
                        CatalogProductEvent.model_validate(payload)
                    )
                elif event_type in {
                    "product.image_updated.v2",
                    "product.image_deleted.v2",
                }:
                    image = ImageMetadata.model_validate(payload)
                    if event_type == "product.image_deleted.v2":
                        image = image.model_copy(
                            update={"key": None, "updated_at": None}
                        )
                    elif image.key is None or image.updated_at is None:
                        raise ValueError(
                            "Image update requires an S3 key and a valid timestamp"
                        )
                    await projector.apply_image(image)
                elif event_type in OWNER_EVENT_TYPES:
                    owner = parse_owner_lifecycle(
                        event_type, message.message_id, message.body
                    )
                    await projector.apply_owner(owner)
                elif event_type == _STOCK_UPDATED or (
                    event_type in _RESERVATION_EVENTS
                    and ("available_stock" in payload or "available" in payload)
                ):
                    version = (
                        payload.get("version")
                        or payload.get("outbox_id")
                        or message_version(message.message_id)
                    )
                    await projector.apply_stock(
                        InventorySnapshot.model_validate(
                            {**payload, "version": version}
                        )
                    )
                elif event_type == ORDER_COMPLETED:
                    order = OrderSale.model_validate(payload)
                    order_event_id = (
                        order.outbox_id
                        or message_version(message.message_id)
                        or order.version
                    )
                    if not order_event_id:
                        raise ValueError(
                            "Order completion requires a positive outbox ID"
                        )
                    # Stable row order prevents lock cycles between overlapping orders.
                    for product_id, quantity in sorted(order.quantities().items()):
                        await projector.apply_sale(
                            product_id, quantity, order.sold_at, order_event_id
                        )
        except ValidationError as exc:
            errors = exc.errors(
                include_url=False, include_context=False, include_input=False
            )
            kinds = ", ".join(str(error["type"]) for error in errors)
            raise ValueError(f"Invalid Catalog card event fields ({kinds})") from None

    return handle


async def main(options: Settings = settings) -> None:
    configure_logging(options.app_env, "catalog-card-projector")
    configure_tracing("catalog-card-projector")
    if not options.catalog_read_model_database_url:
        raise ValueError("CATALOG_READ_MODEL_DATABASE_URL is required")

    engine = build_engine(
        options.catalog_read_model_database_url,
        pool_size=options.db_pool_size,
        max_overflow=options.db_max_overflow,
        pool_recycle=options.db_pool_recycle,
    )
    sessions = async_sessionmaker(engine)
    try:
        async with sessions() as session:
            for row in (CatalogCardRow, CatalogCardOwnerRow, CatalogCardSaleRow):
                await session.execute(select(row).limit(0))
        async with await connect_robust(options.catalog_amqp_url) as connection:
            async with connection.channel() as channel:
                queue = await declare_topology(
                    channel,
                    "catalog",
                    queue_name=QUEUE_NAME,
                    routing_keys=ROUTING_KEYS,
                )
                await consume(
                    queue, build_card_projector_handler(sessions), prefetch_count=1
                )
                logger.info("Catalog card projector started")
                await asyncio.Event().wait()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
