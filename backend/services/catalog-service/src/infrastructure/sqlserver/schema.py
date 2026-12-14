"""Tables provided by the C# Catalog SQL Server migrations."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Identity,
    Integer,
    MetaData,
    Numeric,
    Table,
    Unicode,
    UnicodeText,
    Uuid,
)

metadata = MetaData(schema="dbo")
products = Table(
    "products",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("tenant_id", Uuid),
    Column("name", Unicode(200), nullable=False),
    Column("description", UnicodeText, nullable=False),
    Column("price", Numeric(18, 2), nullable=False),
    Column("category", Unicode(200), nullable=False),
    Column("user_id", Uuid, nullable=False),
    Column("is_active", Boolean, nullable=False),
    Column("search_revision", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
audit = Table(
    "product_audit",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("tenant_id", Uuid),
    Column("product_id", Uuid, nullable=False),
    Column("actor_user_id", Unicode(64)),
    Column("action", Unicode(64), nullable=False),
    Column("description", UnicodeText, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
images = Table(
    "product_images",
    metadata,
    Column("product_id", Uuid, primary_key=True),
    Column("tenant_id", Uuid),
    Column("s3_key", Unicode(512), nullable=False),
    Column("content_type", Unicode(64), nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
owners = Table(
    "owner_read_model",
    metadata,
    Column("user_id", Uuid, primary_key=True),
    Column("is_active", Boolean, nullable=False),
    Column("role", Unicode(32), nullable=False),
    Column("last_applied_outbox_id", BigInteger, nullable=False),
    Column("role_version", BigInteger),
    Column("activity_version", BigInteger),
)

processed_messages = Table(
    "processed_messages",
    metadata,
    Column("message_id", BigInteger, primary_key=True, autoincrement=False),
    Column("event_type", Unicode(200), nullable=False),
    Column("processed_at", DateTime(timezone=True), nullable=False),
    Column("trace_context", Unicode(512)),
)

search_owners = Table(
    "search_owner_state",
    metadata,
    Column("user_id", Uuid, primary_key=True),
    Column("is_active", Boolean, nullable=False),
    Column("last_applied_outbox_id", BigInteger, nullable=False),
)
