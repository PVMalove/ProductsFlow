import uuid
from datetime import UTC, datetime
from pathlib import Path
from runpy import run_path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import Connection, insert, inspect, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from infrastructure.db import user_projection as _user_projection  # noqa: F401
from infrastructure.db.entity_configurations import models as _models

asyncio_session_loop = pytest.mark.asyncio(loop_scope="session")

_VERSIONS_DIR = Path(__file__).parents[2] / "src/infrastructure/db/alembic/versions"
_REVISION_FILES = [
    "0001_support_ticket_creation.py",
    "0002_ticket_status_constraint.py",
    "0003_message_moderation.py",
    "0004_user_deletion_inbox.py",
    "0005_user_projection.py",
    "0006_command_inbox.py",
    "0007_ticket_event_privacy.py",
    "0008_telegram_updates.py",
    "0009_voice_intakes.py",
    "0010_telegram_voice.py",
    "0011_telegram_receipts.py",
    "0012_outbox_leases.py",
]
_REVISIONS = [run_path(str(_VERSIONS_DIR / name)) for name in _REVISION_FILES]

_TABLES = (
    "support_telegram_receipts",
    "support_intakes",
    "support_telegram_updates",
    "support_telegram_grants",
    "support_telegram_links",
    "processed_messages",
    "ticket_messages",
    "tickets",
    "outbox_messages",
    "inbox_messages",
    "user_projection",
)


def _run_revision(
    connection: Connection, revision: dict[str, Any], action: str
) -> None:
    migration_context = MigrationContext.configure(connection)
    with Operations.context(migration_context):
        revision[action]()


def _upgrade_all(connection: Connection) -> None:
    for revision in _REVISIONS[:6]:
        _run_revision(connection, revision, "upgrade")

    ticket_id = uuid.uuid4()
    connection.execute(
        insert(OutboxMessage).values(
            aggregate_type="Ticket",
            aggregate_id=ticket_id,
            event_type="ticket.created.v1",
            payload={"ticket_id": str(ticket_id), "author_id": str(uuid.uuid4())},
            occurred_at=datetime.now(UTC),
        )
    )
    _run_revision(connection, _REVISIONS[6], "upgrade")
    assert connection.scalar(select(OutboxMessage.payload)) == {
        "ticket_id": str(ticket_id)
    }

    for revision in _REVISIONS[7:]:
        _run_revision(connection, revision, "upgrade")


def _downgrade_all(connection: Connection) -> None:
    for revision in reversed(_REVISIONS):
        _run_revision(connection, revision, "downgrade")


def _diff_against_orm_metadata(connection: Connection) -> list[Any]:
    operational_fields = {
        ("column", "lease_id"),
        ("index", "ix_outbox_messages_due"),
        ("index", "ix_outbox_messages_retention"),
    }

    def include_object(
        item: Any, name: str, kind: str, reflected: bool, _compare_to: Any
    ) -> bool:
        return not (
            reflected
            and (kind, name) in operational_fields
            and item.table.name == "outbox_messages"
        )

    schema = inspect(connection)
    assert "lease_id" in {
        column["name"] for column in schema.get_columns("outbox_messages")
    }
    assert {"ix_outbox_messages_due", "ix_outbox_messages_retention"} <= {
        index["name"] for index in schema.get_indexes("outbox_messages")
    }
    migration_context = MigrationContext.configure(
        connection, opts={"include_object": include_object}
    )
    return compare_metadata(migration_context, _models.Base.metadata)


async def _drop_support_schema(db_engine: AsyncEngine) -> None:
    async with db_engine.begin() as connection:
        for table in _TABLES:
            await connection.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))


@asyncio_session_loop
async def test_alembic_upgrade_reproduces_orm_schema_and_downgrade_reverts_cleanly(
    db_engine: AsyncEngine,
) -> None:
    await _drop_support_schema(db_engine)
    try:
        async with db_engine.begin() as connection:
            await connection.run_sync(_upgrade_all)

            diffs = await connection.run_sync(_diff_against_orm_metadata)
            assert diffs == []

            await connection.run_sync(_downgrade_all)

            remaining_tables = await connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = ANY(:tables)"
                ),
                {"tables": list(_TABLES)},
            )
        assert remaining_tables == 0
    finally:
        await _drop_support_schema(db_engine)
