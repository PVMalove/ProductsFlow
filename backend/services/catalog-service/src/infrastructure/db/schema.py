from persistence_postgres.outbox.leased import leased_outbox
from persistence_postgres.outbox.models import Base
from sqlalchemy import Index, MetaData

# Register all Catalog tables before Alembic compares the live schema.
from infrastructure.db import audit as _audit  # noqa: F401
from infrastructure.db import owner_read_model as _owner_read_model  # noqa: F401
from infrastructure.db import processed_messages as _processed_messages  # noqa: F401
from infrastructure.db import product_sales as _product_sales  # noqa: F401
from infrastructure.db import product_stock as _product_stock  # noqa: F401
from infrastructure.db import search_owner_state as _search_owner_state  # noqa: F401


def catalog_metadata() -> MetaData:
    """Use a separate outbox mapping so the shared writer remains portable."""
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.tables.values():
        if table.key != leased_outbox.key:
            table.to_metadata(metadata)
    outbox = leased_outbox.to_metadata(metadata)
    Index(
        "ix_outbox_messages_retention",
        outbox.c.published_at,
        outbox.c.id,
        postgresql_where=outbox.c.published_at.is_not(None),
    )
    return metadata
