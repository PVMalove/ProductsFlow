import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime

from aio_pika.abc import AbstractIncomingMessage
from messaging_rabbitmq.consumer import consume
from observability_core.tracing import configure_tracing
from prometheus_client import start_http_server

from core.application.owner_lifecycle import (
    SEARCH_OWNER_EVENT_TYPES,
    parse_owner_lifecycle,
    project_owner_search_state,
)
from core.application.ports import (
    OwnerSearchStateStore,
    ProductSearchIndexer,
)
from core.application.search_snapshot import (
    ProductSearchSnapshot,
    ProductSearchTombstone,
)
from core.application.tenant_scope import parse_catalog_tenant
from core.container import Container, build_worker_container, resolve, resources
from infrastructure.db.search_owner_state import SqlOwnerSearchStateStore
from infrastructure.metrics.search_metrics import (
    SEARCH_INDEXING_LAG,
    PendingEventTracker,
    poll_dlq_depth,
)
from infrastructure.search.topology import (
    SEARCH_EVENTS_QUEUE_NAME,
    declare_search_events_queue,
)
from infrastructure.settings import settings
from infrastructure.sqlserver.search import SqlServerOwnerSearchStateStore

logger = logging.getLogger(__name__)

PRODUCT_EVENT_TYPES = frozenset(
    {
        "product.created.v2",
        "product.updated.v2",
        "product.activated.v2",
        "product.deactivated.v2",
        "product.deleted.v2",
    }
)

_SEARCH_EVENT_TYPES = PRODUCT_EVENT_TYPES | SEARCH_OWNER_EVENT_TYPES


def _event_type(message: AbstractIncomingMessage) -> str:
    event_type = message.type or message.routing_key
    if event_type not in _SEARCH_EVENT_TYPES:
        raise ValueError(f"Unsupported search worker event type: {event_type!r}")
    return event_type


def _message_id(message: AbstractIncomingMessage) -> int:
    raw_message_id = message.message_id
    try:
        message_id = int(raw_message_id) if raw_message_id is not None else 0
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid outbox message id: {raw_message_id!r}") from exc
    if message_id <= 0:
        raise ValueError(f"Invalid outbox message id: {raw_message_id!r}")
    return message_id


def _parse_product_snapshot(body: bytes) -> ProductSearchSnapshot:
    try:
        payload: object = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Product event payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Product event payload must be a JSON object")
    try:
        product_id = uuid.UUID(str(payload["product_id"]))
        user_id = uuid.UUID(str(payload["user_id"]))
        tenant_raw = payload.get("tenant_id")
        tenant_id = None if tenant_raw is None else parse_catalog_tenant([tenant_raw])
        name = payload["name"]
        description = payload["description"]
        category = payload["category"]
        price = payload["price"]
        is_active = payload["is_active"]
        search_revision = payload["search_revision"]
        created_at_raw = payload["created_at"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Product event payload is incomplete") from exc
    if (
        not isinstance(name, str)
        or not isinstance(description, str)
        or not isinstance(category, str)
        or isinstance(price, bool)
        or not isinstance(price, (int, float))
        or not isinstance(is_active, bool)
        or isinstance(search_revision, bool)
        or not isinstance(search_revision, int)
        or search_revision < 1
        or not isinstance(created_at_raw, str)
    ):
        raise ValueError("Product event payload has invalid field types")
    try:
        created_at = datetime.fromisoformat(created_at_raw)
    except ValueError as exc:
        raise ValueError("Product event payload has an invalid created_at") from exc
    return ProductSearchSnapshot(
        product_id=product_id,
        user_id=user_id,
        name=name,
        description=description,
        category=category,
        price=float(price),
        is_active=is_active,
        search_revision=search_revision,
        created_at=created_at,
        tenant_id=tenant_id,
    )


def _parse_product_tombstone(body: bytes) -> ProductSearchTombstone:
    try:
        payload: object = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Product tombstone payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Product tombstone payload must be a JSON object")
    try:
        product_id = uuid.UUID(str(payload["product_id"]))
        user_id = uuid.UUID(str(payload["user_id"]))
        search_revision = payload["search_revision"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Product tombstone payload is incomplete") from exc
    if (
        isinstance(search_revision, bool)
        or not isinstance(search_revision, int)
        or search_revision < 1
    ):
        raise ValueError("Product tombstone payload has invalid search_revision")
    tenant_raw = payload.get("tenant_id")
    tenant_id = None if tenant_raw is None else parse_catalog_tenant([tenant_raw])
    return ProductSearchTombstone(
        product_id=product_id,
        user_id=user_id,
        search_revision=search_revision,
        tenant_id=tenant_id,
    )


async def handle_product_event(
    message: AbstractIncomingMessage,
    indexer: ProductSearchIndexer,
    owner_states: OwnerSearchStateStore,
) -> None:
    """Always re-derives `owner_is_active` from local Owner Search State
    rather than the incoming event (which never carries it) — otherwise a
    delayed Product event would silently reset visibility for an already
    hidden owner (issue #288 acceptance criterion 3)."""
    event_type = _event_type(message)
    snapshot = _parse_product_snapshot(message.body)
    async with owner_states.for_indexing(snapshot.user_id) as owner_state:
        owner_is_active = owner_state.is_active if owner_state is not None else False
        if owner_state is not None:
            snapshot = replace(
                snapshot, owner_version=owner_state.last_applied_outbox_id
            )
        await indexer.index(snapshot, owner_is_active=owner_is_active)
    logger.info(
        "catalog-search-worker: indexed %s for product %s at revision %s "
        "(owner_is_active=%s)",
        event_type,
        snapshot.product_id,
        snapshot.search_revision,
        owner_is_active,
    )


async def handle_product_tombstone(
    message: AbstractIncomingMessage, indexer: ProductSearchIndexer
) -> None:
    _event_type(message)
    tombstone = _parse_product_tombstone(message.body)
    await indexer.delete(tombstone)
    logger.info(
        "catalog-search-worker: deleted product %s at revision %s",
        tombstone.product_id,
        tombstone.search_revision,
    )


async def handle_owner_event(
    message: AbstractIncomingMessage,
    indexer: ProductSearchIndexer,
    owner_states: OwnerSearchStateStore,
) -> None:
    event_type = message.type or message.routing_key
    event = parse_owner_lifecycle(event_type, message.message_id, message.body)
    applied = await project_owner_search_state(event, owner_states, indexer)
    logger.info(
        "catalog-search-worker: received %s for user %s at outbox version %s "
        "(applied=%s)",
        event_type,
        event.user_id,
        event.version,
        applied,
    )


async def handle_search_event(
    message: AbstractIncomingMessage,
    indexer: ProductSearchIndexer,
    owner_states: OwnerSearchStateStore,
) -> None:
    event_type = _event_type(message)
    if event_type == "product.deleted.v2":
        await handle_product_tombstone(message, indexer)
    elif event_type in PRODUCT_EVENT_TYPES:
        await handle_product_event(message, indexer, owner_states)
    else:
        await handle_owner_event(message, indexer, owner_states)


def _tracking_key(message: AbstractIncomingMessage) -> tuple[int, datetime] | None:
    """Возвращает `(message_id, occurred_at)` для отслеживания в
    `PendingEventTracker` (issue #293), либо `None`, если у сообщения нет
    того, что для этого нужно — тогда обработка идёт как обычно, просто без
    метрик наблюдаемости для этого конкретного сообщения."""
    try:
        message_id = _message_id(message)
    except ValueError:
        return None
    occurred_at = message.timestamp
    if occurred_at is None:
        return None
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=UTC)
    return message_id, occurred_at


def build_search_event_handler(
    indexer: ProductSearchIndexer,
    owner_states: OwnerSearchStateStore,
    tracker: PendingEventTracker,
) -> Callable[[AbstractIncomingMessage], Awaitable[None]]:
    async def _handler(message: AbstractIncomingMessage) -> None:
        tracking_key = _tracking_key(message)
        if tracking_key is not None:
            await tracker.mark_received(*tracking_key)
        try:
            await handle_search_event(message, indexer, owner_states)
        finally:
            if tracking_key is not None:
                await tracker.mark_done(tracking_key[0])
        if tracking_key is not None and _event_type(message) in PRODUCT_EVENT_TYPES:
            _, occurred_at = tracking_key
            lag_seconds = (datetime.now(UTC) - occurred_at).total_seconds()
            SEARCH_INDEXING_LAG.observe(max(lag_seconds, 0.0))

    return _handler


async def main(container: Container | None = None) -> None:
    """Runs the dedicated Catalog Product-to-OpenSearch projection worker."""
    configure_tracing("catalog-search-worker")
    graph = container if container is not None else build_worker_container(settings)
    async with resources(
        graph.engine, graph.sessionmaker, graph.open_search, graph.rabbitmq
    ):
        session_factory = await resolve(graph.sessionmaker)
        owner_states: OwnerSearchStateStore = (
            SqlServerOwnerSearchStateStore(session_factory)
            if bool(graph.config.catalog_sqlserver_database_url())
            else SqlOwnerSearchStateStore(session_factory)
        )
        indexer = await resolve(graph.open_search)
        connection = await resolve(graph.rabbitmq)
        tracker = PendingEventTracker()
        metrics_server, _ = start_http_server(
            graph.config.catalog_search_worker_metrics_port()
        )
        try:
            dlq_poll_task = asyncio.create_task(
                poll_dlq_depth(
                    management_url=graph.config.catalog_rabbitmq_management_url(),
                    username=graph.config.catalog_rabbitmq_management_user(),
                    password=graph.config.catalog_rabbitmq_management_password(),
                    queue_name=SEARCH_EVENTS_QUEUE_NAME,
                    interval_seconds=graph.config.catalog_search_dlq_poll_interval_seconds(),
                )
            )
            try:
                channel = await connection.channel()
                queue = await declare_search_events_queue(channel)
                await consume(
                    queue, build_search_event_handler(indexer, owner_states, tracker)
                )
                logger.info("catalog-search-worker: search event consumer started")
                await asyncio.Future()
            finally:
                dlq_poll_task.cancel()
                with suppress(asyncio.CancelledError):
                    await dlq_poll_task
        finally:
            await asyncio.to_thread(metrics_server.shutdown)
            metrics_server.server_close()


if __name__ == "__main__":
    asyncio.run(main())
