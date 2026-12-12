"""Hash-partition Inventory stock by product ID."""

from alembic import op

revision = "0c8e791665e4"
down_revision = "303f12d47eb7"
branch_labels = None
depends_on = None

_COPY_COLUMNS = "product_id, quantity, reserved, version"


def upgrade() -> None:
    # Keep the data copy and table swap in one Alembic transaction.
    op.execute("LOCK TABLE inventory IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE inventory RENAME TO inventory_unpartitioned")
    op.execute(
        "ALTER TABLE inventory_unpartitioned RENAME CONSTRAINT inventory_pkey "
        "TO inventory_unpartitioned_pkey"
    )
    op.execute("""
        CREATE TABLE inventory (
            LIKE inventory_unpartitioned INCLUDING DEFAULTS INCLUDING CONSTRAINTS,
            CONSTRAINT inventory_pkey PRIMARY KEY (product_id)
        ) PARTITION BY HASH (product_id)
    """)
    for remainder in range(8):
        op.execute(f"""
            CREATE TABLE inventory_p{remainder} PARTITION OF inventory
            FOR VALUES WITH (MODULUS 8, REMAINDER {remainder})
            WITH (
                fillfactor = 80,
                autovacuum_vacuum_scale_factor = 0.02,
                autovacuum_vacuum_threshold = 100,
                autovacuum_analyze_scale_factor = 0.01,
                autovacuum_analyze_threshold = 100
            )
        """)
    op.execute(f"""
        INSERT INTO inventory ({_COPY_COLUMNS})
        SELECT {_COPY_COLUMNS} FROM inventory_unpartitioned
    """)
    op.execute("DROP TABLE inventory_unpartitioned")


def downgrade() -> None:
    op.execute("LOCK TABLE inventory IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE inventory RENAME TO inventory_partitioned")
    op.execute(
        "ALTER TABLE inventory_partitioned RENAME CONSTRAINT inventory_pkey "
        "TO inventory_partitioned_pkey"
    )
    op.execute("""
        CREATE TABLE inventory (
            LIKE inventory_partitioned INCLUDING DEFAULTS INCLUDING CONSTRAINTS,
            CONSTRAINT inventory_pkey PRIMARY KEY (product_id)
        )
    """)
    op.execute(f"""
        INSERT INTO inventory ({_COPY_COLUMNS})
        SELECT {_COPY_COLUMNS} FROM inventory_partitioned
    """)
    op.execute("DROP TABLE inventory_partitioned")
