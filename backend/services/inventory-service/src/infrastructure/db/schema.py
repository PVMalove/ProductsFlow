from alembic.runtime.environment import NameFilterParentNames, NameFilterType
from persistence_postgres.outbox.leased import leased_outbox
from persistence_postgres.outbox.models import Base
from sqlalchemy import MetaData

from infrastructure.db import audit as _audit  # noqa: F401
from infrastructure.db import kafka_outbox as _kafka_outbox  # noqa: F401


def migration_metadata() -> MetaData:
    """The Inventory outbox uses lease columns beyond the shared writer model."""
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.tables.values():
        if table.key != leased_outbox.key:
            table.to_metadata(metadata)
    leased_outbox.to_metadata(metadata)
    return metadata


def include_migration_name(
    name: str | None, type_: NameFilterType, parent_names: NameFilterParentNames
) -> bool:
    """Alembic manages the stock partitions together with their parent table."""
    return not (
        type_ == "table"
        and parent_names["schema_name"] is None
        and name in {f"inventory_p{remainder}" for remainder in range(8)}
    )
