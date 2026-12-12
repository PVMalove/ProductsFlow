"""Create streams and import the current state of legacy products."""

from alembic import op
from persistence_postgres.event_store import event_store_metadata
from sqlalchemy import text

revision = "a89115c2da43"
down_revision = "45f4ba7d9961"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    event_store_metadata.create_all(connection, checkfirst=False)
    connection.execute(text("LOCK TABLE products IN SHARE MODE"))
    connection.execute(
        text("""
            INSERT INTO event_streams (aggregate_type, aggregate_id, version)
            SELECT 'Product', id, 1 FROM products
        """)
    )
    connection.execute(
        text("""
            INSERT INTO event_store_events
                (aggregate_type, aggregate_id, version, event_id, event_type,
                 data, occurred_at)
            SELECT 'Product', id, 1, gen_random_uuid(), 'product.imported.v1',
                   jsonb_build_object(
                       'schemaVersion', 1, 'userId', user_id,
                       'searchRevision', search_revision, 'state',
                       jsonb_build_object(
                           'id', id, 'name', name, 'description', description,
                           'price', price, 'category', category, 'userId', user_id,
                           'isActive', is_active, 'searchRevision', search_revision,
                           'createdAt', to_char(created_at,
                               'YYYY-MM-DD"T"HH24:MI:SS.US') || 'Z'
                       )
                   )::text, created_at AT TIME ZONE 'UTC'
            FROM products
        """)
    )


def downgrade() -> None:
    event_store_metadata.drop_all(op.get_bind(), checkfirst=False)
