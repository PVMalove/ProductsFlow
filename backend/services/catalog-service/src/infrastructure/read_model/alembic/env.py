from alembic import context

config = context.config
context.configure(
    connection=config.attributes["connection"],
    version_table="alembic_catalog_read_model",
)
with context.begin_transaction():
    context.run_migrations()
