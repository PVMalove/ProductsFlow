"""Catalog writer schema migrations shared with the C# SQL Server deployment."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

# These revisions describe the same DDL as the Catalog EF Core migration
# history. The shared history and lock allow either host to provision a database.
_REVISIONS = (
    (
        "20261124154702_InitialCatalogSqlServer",
        """
        CREATE TABLE dbo.command_inbox (
            message_id nvarchar(200) NOT NULL,
            consumer nvarchar(200) NOT NULL,
            processed_at datetimeoffset NOT NULL,
            CONSTRAINT PK_command_inbox PRIMARY KEY (message_id, consumer)
        );
        CREATE TABLE dbo.event_streams (
            aggregate_type nvarchar(200) NOT NULL,
            aggregate_id uniqueidentifier NOT NULL,
            version bigint NOT NULL,
            CONSTRAINT PK_event_streams PRIMARY KEY (aggregate_type, aggregate_id)
        );
        CREATE TABLE dbo.outbox_messages (
            id bigint IDENTITY(1,1) NOT NULL,
            aggregate_type nvarchar(200) NOT NULL,
            aggregate_id uniqueidentifier NOT NULL,
            event_type nvarchar(200) NOT NULL,
            payload nvarchar(max) NOT NULL,
            occurred_at datetimeoffset NOT NULL,
            published_at datetimeoffset NULL,
            attempts int NOT NULL DEFAULT 0,
            next_attempt_at datetimeoffset NULL,
            trace_context nvarchar(512) NULL,
            CONSTRAINT PK_outbox_messages PRIMARY KEY (id),
            CONSTRAINT CK_outbox_messages_payload_json CHECK (ISJSON(payload) = 1)
        );
        CREATE TABLE dbo.owner_read_model (
            user_id uniqueidentifier NOT NULL,
            role nvarchar(32) NOT NULL,
            is_active bit NOT NULL,
            last_applied_outbox_id bigint NOT NULL,
            role_version bigint NULL,
            activity_version bigint NULL,
            CONSTRAINT PK_owner_read_model PRIMARY KEY (user_id)
        );
        CREATE TABLE dbo.processed_messages (
            message_id bigint NOT NULL,
            event_type nvarchar(200) NOT NULL,
            processed_at datetimeoffset NOT NULL,
            trace_context nvarchar(512) NULL,
            CONSTRAINT PK_processed_messages PRIMARY KEY (message_id)
        );
        CREATE TABLE dbo.product_audit (
            id bigint IDENTITY(1,1) NOT NULL,
            product_id uniqueidentifier NOT NULL,
            actor_user_id nvarchar(64) NULL,
            action nvarchar(64) NOT NULL,
            description nvarchar(max) NOT NULL,
            created_at datetimeoffset NOT NULL,
            CONSTRAINT PK_product_audit PRIMARY KEY (id)
        );
        CREATE TABLE dbo.products (
            id uniqueidentifier NOT NULL,
            name nvarchar(200) NOT NULL,
            description nvarchar(max) NOT NULL,
            price decimal(18,2) NOT NULL,
            category nvarchar(200) NOT NULL,
            user_id uniqueidentifier NOT NULL,
            is_active bit NOT NULL,
            search_revision int NOT NULL,
            created_at datetimeoffset NOT NULL,
            CONSTRAINT PK_products PRIMARY KEY (id)
        );
        CREATE TABLE dbo.search_owner_state (
            user_id uniqueidentifier NOT NULL,
            is_active bit NOT NULL,
            last_applied_outbox_id bigint NOT NULL,
            CONSTRAINT PK_search_owner_state PRIMARY KEY (user_id)
        );
        CREATE TABLE dbo.event_store_events (
            aggregate_type nvarchar(200) NOT NULL,
            aggregate_id uniqueidentifier NOT NULL,
            version bigint NOT NULL,
            event_id uniqueidentifier NOT NULL,
            event_type nvarchar(200) NOT NULL,
            data nvarchar(max) NOT NULL,
            occurred_at datetimeoffset NOT NULL,
            actor_id uniqueidentifier NULL,
            trace_context nvarchar(512) NULL,
            CONSTRAINT PK_event_store_events
                PRIMARY KEY (aggregate_type, aggregate_id, version),
            CONSTRAINT FK_event_store_events_event_streams_aggregate_type_aggregate_id
                FOREIGN KEY (aggregate_type, aggregate_id)
                REFERENCES dbo.event_streams (aggregate_type, aggregate_id),
            CONSTRAINT CK_event_store_events_data_json CHECK (ISJSON(data) = 1)
        );
        CREATE TABLE dbo.product_images (
            product_id uniqueidentifier NOT NULL,
            s3_key nvarchar(512) NOT NULL,
            content_type nvarchar(64) NOT NULL,
            size_bytes int NOT NULL,
            created_at datetimeoffset NOT NULL,
            updated_at datetimeoffset NOT NULL,
            CONSTRAINT PK_product_images PRIMARY KEY (product_id),
            CONSTRAINT FK_product_images_products_product_id
                FOREIGN KEY (product_id) REFERENCES dbo.products (id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX UX_event_store_events_event_id
            ON dbo.event_store_events (event_id);
        CREATE INDEX IX_outbox_messages_unpublished
            ON dbo.outbox_messages (next_attempt_at, id) WHERE published_at IS NULL;
        CREATE INDEX IX_owner_read_model_user_active
            ON dbo.owner_read_model (user_id, is_active);
        CREATE INDEX IX_product_audit_product_created_id
            ON dbo.product_audit (product_id, created_at, id);
        CREATE INDEX IX_products_active_created_id
            ON dbo.products (is_active, created_at, id) WHERE is_active = 1;
        CREATE INDEX IX_products_active_price_id
            ON dbo.products (is_active, price, id) WHERE is_active = 1;
        CREATE INDEX IX_products_category_price_id
            ON dbo.products (category, price, id) WHERE is_active = 1;
        CREATE INDEX IX_products_user_id ON dbo.products (user_id);
        """,
    ),
    (
        "20261124154804_CatalogOutboxLease",
        "ALTER TABLE dbo.outbox_messages ADD lease_id uniqueidentifier NULL;",
    ),
    (
        "20261124170720_CatalogTenantIsolation",
        """
        ALTER TABLE dbo.products ADD tenant_id uniqueidentifier NULL;
        ALTER TABLE dbo.product_images ADD tenant_id uniqueidentifier NULL;
        ALTER TABLE dbo.product_audit ADD tenant_id uniqueidentifier NULL;
        CREATE TABLE dbo.catalog_tenant_memberships (
            tenant_id uniqueidentifier NOT NULL,
            user_id uniqueidentifier NOT NULL,
            CONSTRAINT PK_catalog_tenant_memberships PRIMARY KEY (tenant_id, user_id)
        );
        CREATE INDEX ix_catalog_products_tenant_created
            ON dbo.products (tenant_id, is_active, created_at, id);
        CREATE INDEX ix_catalog_products_tenant_price
            ON dbo.products (tenant_id, is_active, price, id);
        """,
    ),
    (
        "20261130094500_CatalogOutboxRetentionIndexes",
        """
        CREATE INDEX IX_outbox_messages_published_retention
            ON dbo.outbox_messages (published_at, id) WHERE published_at IS NOT NULL;
        CREATE INDEX IX_outbox_messages_unpublished_age
            ON dbo.outbox_messages (occurred_at) WHERE published_at IS NULL;
        """,
    ),
)

_HISTORY = """
IF OBJECT_ID('dbo.__EFMigrationsHistory', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.__EFMigrationsHistory (
        MigrationId nvarchar(150) NOT NULL,
        ProductVersion nvarchar(32) NOT NULL,
        CONSTRAINT PK___EFMigrationsHistory PRIMARY KEY (MigrationId)
    );
END;
"""

_LOCK = text("""
DECLARE @result int;
EXEC @result = sp_getapplock
    @Resource = '__EFMigrationsLock',
    @LockMode = 'Exclusive',
    @LockOwner = 'Transaction',
    @LockTimeout = 60000;
SELECT @result;
""")


async def migrate_catalog(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        lock_status = await connection.scalar(_LOCK)
        if lock_status is None or lock_status < 0:
            raise RuntimeError(
                "Could not lock the Catalog SQL Server migration history"
            )
        await connection.exec_driver_sql(_HISTORY)
        applied = set(
            (
                await connection.scalars(
                    text("SELECT MigrationId FROM dbo.__EFMigrationsHistory")
                )
            ).all()
        )
        revisions = [revision for revision, _ in _REVISIONS]
        completed = [revision for revision in revisions if revision in applied]
        if completed != revisions[: len(completed)]:
            raise RuntimeError("Catalog SQL Server migration history has gaps")
        for revision, ddl in _REVISIONS[len(completed) :]:
            await connection.exec_driver_sql(ddl)
            await connection.execute(
                text("""
                    INSERT INTO dbo.__EFMigrationsHistory (MigrationId, ProductVersion)
                    VALUES (:migration_id, '10.0.0')
                """),
                {"migration_id": revision},
            )
