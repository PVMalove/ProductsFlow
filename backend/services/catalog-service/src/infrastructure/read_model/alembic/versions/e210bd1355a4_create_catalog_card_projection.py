"""Create a fresh Catalog read database with the PostgreSQL schema used by C#."""

from alembic import op

revision = "e210bd1355a4"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE catalog_product_cards (
            product_id uuid CONSTRAINT catalog_product_cards_pkey PRIMARY KEY,
            tenant_id uuid,
            name varchar(200) NOT NULL,
            description text NOT NULL,
            price numeric(18, 2) NOT NULL,
            category varchar(200) NOT NULL,
            status varchar(16) NOT NULL,
            created_at_utc timestamptz NOT NULL,
            image_s3_key varchar(512),
            image_updated_at_utc timestamptz,
            owner_id uuid NOT NULL,
            owner_role varchar(32) NOT NULL,
            owner_is_active boolean NOT NULL,
            available_stock integer NOT NULL DEFAULT 0,
            reserved_stock integer NOT NULL DEFAULT 0,
            total_sold_count bigint NOT NULL DEFAULT 0,
            last_sold_at_utc timestamptz,
            catalog_search_revision integer NOT NULL DEFAULT 0,
            owner_projection_version bigint NOT NULL DEFAULT 0,
            inventory_projection_version bigint NOT NULL DEFAULT 0,
            order_projection_version bigint NOT NULL DEFAULT 0,
            legacy_order_cutoff bigint NOT NULL DEFAULT 0
        ) WITH (
            fillfactor = 85,
            autovacuum_vacuum_scale_factor = 0.02,
            autovacuum_vacuum_threshold = 500,
            autovacuum_analyze_scale_factor = 0.01,
            autovacuum_analyze_threshold = 500
        )
        """)
    op.execute("""
        CREATE TABLE catalog_card_owners (
            identity_id uuid CONSTRAINT "PK_catalog_card_owners" PRIMARY KEY,
            identity_role varchar(32),
            identity_is_active boolean,
            role_version bigint NOT NULL,
            activity_version bigint NOT NULL
        ) WITH (
            fillfactor = 85,
            autovacuum_vacuum_scale_factor = 0.02,
            autovacuum_vacuum_threshold = 200,
            autovacuum_analyze_scale_factor = 0.01,
            autovacuum_analyze_threshold = 200
        )
        """)
    op.execute("""
        CREATE TABLE catalog_card_sales_events (
            product_id uuid NOT NULL,
            order_event_id bigint NOT NULL,
            CONSTRAINT "PK_catalog_card_sales_events" PRIMARY KEY (product_id, order_event_id)
        ) WITH (
            autovacuum_vacuum_insert_scale_factor = 0.05,
            autovacuum_vacuum_insert_threshold = 1000,
            autovacuum_analyze_scale_factor = 0.02,
            autovacuum_analyze_threshold = 1000
        )
        """)
    op.execute("""
        CREATE TABLE processed_read_model_events (
            event_id uuid CONSTRAINT processed_read_model_events_pkey PRIMARY KEY,
            source varchar(32) NOT NULL,
            processed_at_utc timestamptz NOT NULL
        ) WITH (
            autovacuum_vacuum_scale_factor = 0.02,
            autovacuum_vacuum_threshold = 500,
            autovacuum_analyze_scale_factor = 0.01,
            autovacuum_analyze_threshold = 500
        )
        """)
    op.create_index("ix_catalog_cards_owner_id", "catalog_product_cards", ["owner_id"])
    for name, columns, where in (
        ("public_newest", "created_at_utc DESC, product_id DESC", "status = 'active'"),
        ("public_popular", "total_sold_count DESC, product_id DESC", "status = 'active'"),
        ("public_price", "price, product_id", "status = 'active'"),
        ("public_in_stock", "category, total_sold_count, product_id", "status = 'active' AND available_stock > 0"),
        ("tenant_newest", "tenant_id, created_at_utc DESC, product_id DESC", "status = 'active' AND tenant_id IS NOT NULL"),
        ("tenant_price", "tenant_id, price, product_id", "status = 'active' AND tenant_id IS NOT NULL"),
    ):
        op.execute(
            f"CREATE INDEX ix_catalog_cards_{name} ON catalog_product_cards ({columns}) WHERE {where}"
        )


def downgrade() -> None:
    op.drop_table("processed_read_model_events")
    op.drop_table("catalog_card_sales_events")
    op.drop_table("catalog_card_owners")
    op.drop_table("catalog_product_cards")
