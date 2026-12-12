from collections.abc import AsyncIterator
from uuid import UUID

from pydantic import TypeAdapter
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from pymongo.write_concern import WriteConcern

from contracts.inventory import ReservationProjectionView, StockProjectionView
from core.application.inventory_projection import Document, InventoryProjection

STOCK_COLLECTION = "inventory_stock_views"
RESERVATION_COLLECTION = "inventory_reservation_views"

_STOCK_VIEW = TypeAdapter(StockProjectionView)
_RESERVATION_VIEW = TypeAdapter(ReservationProjectionView)


class MongoInventoryReadModel:
    def __init__(self, database: AsyncDatabase[Document]) -> None:
        self._database = database
        self._stock = database[STOCK_COLLECTION]
        self._reservations = database[RESERVATION_COLLECTION]

    async def ping(self) -> None:
        await self._database.command(
            "ping", read_preference=self._database.read_preference
        )

    async def ensure_indexes(self) -> None:
        await self._stock.create_index(
            "available", name="idx_inventory_stock_available"
        )
        await self._reservations.create_index(
            [("status", 1), ("expires_at_utc", 1)],
            name="idx_inventory_reservation_status_expires",
        )

    async def get_stock(self, product_id: UUID) -> StockProjectionView | None:
        document = await self._stock.find_one({"_id": str(product_id)})
        return (
            _STOCK_VIEW.validate_python(document | {"product_id": product_id})
            if document
            else None
        )

    async def get_reservation(self, order_id: UUID) -> ReservationProjectionView | None:
        document = await self._reservations.find_one({"_id": str(order_id)})
        return (
            _RESERVATION_VIEW.validate_python(document | {"order_id": order_id})
            if document
            else None
        )

    async def upsert(self, projection: InventoryProjection) -> None:
        collection = self._stock if projection.kind == "stock" else self._reservations
        document = projection.document
        identity = {"_id": document["_id"]}
        newer_version = {
            "$lt": [
                {"$ifNull": ["$projection_version", -1]},
                document["projection_version"],
            ]
        }
        replace_if_newer = [
            {
                "$replaceWith": {
                    "$cond": [newer_version, {"$literal": document}, "$$ROOT"]
                }
            }
        ]
        try:
            await collection.update_one(identity, replace_if_newer, upsert=True)
        except DuplicateKeyError:
            # Another worker inserted this ID between the query and the upsert.
            await collection.update_one(identity, replace_if_newer)


async def open_read_model(
    url: str,
    database: str,
    write_concern: str,
    read_preference: str,
    max_staleness_seconds: int,
) -> AsyncIterator[MongoInventoryReadModel | None]:
    if not url:
        yield None
        return
    concern = {
        "majority": WriteConcern(w="majority", j=True),
        "w1": WriteConcern(w=1),
        "acknowledged": WriteConcern(w=1),
    }[write_concern]
    async with AsyncMongoClient[Document](
        url,
        timeoutMS=5000,
        tz_aware=True,
        readPreference=read_preference,
        maxStalenessSeconds=-1
        if read_preference == "primary"
        else max_staleness_seconds,
    ) as client:
        yield MongoInventoryReadModel(
            client.get_database(database, write_concern=concern)
        )
