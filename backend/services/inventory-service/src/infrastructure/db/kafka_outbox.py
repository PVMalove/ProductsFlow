from persistence_postgres.outbox.models import Base
from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql.functions import coalesce

kafka_outbox = Table(
    "inventory_kafka_outbox",
    Base.metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=False),
    Column("aggregate_type", Text, nullable=False),
    Column("aggregate_id", Uuid, nullable=False),
    Column("event_type", Text, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("trace_context", Text),
    Column("published_at", DateTime(timezone=True)),
    Column("attempts", Integer, server_default="0", nullable=False),
    Column("next_attempt_at", DateTime(timezone=True)),
    Column("lease_id", Uuid),
)
Index(
    "ix_inventory_kafka_outbox_due",
    coalesce(kafka_outbox.c.next_attempt_at, kafka_outbox.c.occurred_at),
    kafka_outbox.c.id,
    postgresql_where=kafka_outbox.c.published_at.is_(None),
)
