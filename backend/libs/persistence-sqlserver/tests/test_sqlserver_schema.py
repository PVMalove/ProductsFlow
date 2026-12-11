from sqlalchemy import Table
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from persistence_sqlserver.event_store import events_table, streams
from persistence_sqlserver.messaging import inbox, outbox


def test_schema_contains_named_inbox_and_event_deduplication_keys() -> None:
    dialect = mssql.dialect()

    def emit(table: Table) -> str:
        return str(CreateTable(table).compile(dialect=dialect))

    assert "PRIMARY KEY" in emit(streams)
    assert "ux_event_store_events_event_id" in emit(events_table)
    assert "pk_command_inbox" in emit(inbox)
    assert "ISJSON(payload)" in emit(outbox)
