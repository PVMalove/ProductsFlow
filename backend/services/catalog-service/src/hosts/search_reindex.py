"""Operator entry point for targeted rebuilds and nightly reconciliation."""

import argparse
import asyncio
import uuid

from core.application.search_reindex import ReindexPolicy, SearchReindexJob
from core.container import Container, build_container, resolve, resources
from infrastructure.search.snapshot_source import PostgresProductSearchSnapshotSource
from infrastructure.settings import settings


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Repair Catalog search projection")
    parser.add_argument(
        "--reconcile-only",
        action="store_true",
        help="repair the active alias from PostgreSQL without an alias switch",
    )
    parser.add_argument(
        "--product-id",
        type=uuid.UUID,
        help="repair one existing Product from PostgreSQL",
    )
    return parser.parse_args()


async def run(
    *,
    reconcile_only: bool,
    product_id: uuid.UUID | None = None,
    container: Container | None = None,
) -> None:
    graph = container if container is not None else build_container(settings)
    async with resources(graph.engine, graph.sessionmaker, graph.open_search):
        session_factory = await resolve(graph.sessionmaker)
        indexer = await resolve(graph.open_search)
        job = SearchReindexJob(
            PostgresProductSearchSnapshotSource(session_factory),
            indexer,
            policy=ReindexPolicy(
                batch_size=graph.config.catalog_search_reindex_batch_size(),
                throttle_seconds=graph.config.catalog_search_reconcile_throttle_seconds(),
            ),
        )
        if product_id is not None:
            await job.reindex_product(product_id)
        elif reconcile_only:
            await job.reconcile_live()
        else:
            await job.rebuild()


def main() -> None:
    args = _arguments()
    asyncio.run(run(reconcile_only=args.reconcile_only, product_id=args.product_id))


if __name__ == "__main__":
    main()
