from persistence_postgres.outbox.leased import leased_outbox
from persistence_postgres.outbox.models import Base
from sqlalchemy import Index, MetaData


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
