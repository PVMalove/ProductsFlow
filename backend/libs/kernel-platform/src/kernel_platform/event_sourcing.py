"""Versioned event streams and the transactional event store port."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from kernel_domain.errors import Error
from kernel_domain.result import Result


@dataclass(frozen=True)
class EventStreamId:
    aggregate_type: str
    aggregate_id: UUID

    def __post_init__(self) -> None:
        if not self.aggregate_type.strip() or len(self.aggregate_type) > 200:
            raise ValueError(
                "An aggregate type between 1 and 200 characters is required"
            )
        if not self.aggregate_id.int:
            raise ValueError("An aggregate ID is required")


@dataclass(frozen=True)
class PendingEvent:
    event_id: UUID
    event_type: str
    data: str
    occurred_at: datetime
    actor_id: UUID | None = None
    trace_context: str | None = None

    def __post_init__(self) -> None:
        if (
            not self.event_id.int
            or not self.event_type.strip()
            or len(self.event_type) > 200
        ):
            raise ValueError("A unique event ID and an event type are required")
        if self.occurred_at.utcoffset() is None:
            raise ValueError("Event timestamps must include a time zone")
        if not isinstance(
            json.loads(self.data, parse_constant=_invalid_json_constant), dict
        ):
            raise ValueError("Event data must be a JSON object")


def _invalid_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


@dataclass(frozen=True)
class RecordedEvent:
    version: int
    event: PendingEvent


@dataclass(frozen=True)
class EventStream:
    id: EventStreamId
    version: int
    events: tuple[RecordedEvent, ...]

    def __post_init__(self) -> None:
        if (
            self.version < 1
            or len(self.events) != self.version
            or any(
                event.version != index
                for index, event in enumerate(self.events, start=1)
            )
        ):
            raise ValueError("Event stream has missing or invalid versions")


class EventStore(Protocol):
    async def read(
        self,
        stream: EventStreamId,  # noqa
        *,
        for_update: bool = False,  # noqa
    ) -> EventStream | None: ...

    async def append(
        self,
        stream: EventStreamId,  # noqa
        expected_version: int,
        events: Sequence[PendingEvent],
    ) -> Result[int]: ...


def next_version(expected_version: int, events: Sequence[PendingEvent]) -> int:
    if expected_version < 0:
        raise ValueError("Expected version must be nonnegative")
    if not events or len({event.event_id for event in events}) != len(events):
        raise ValueError("A nonempty batch of uniquely identified events is required")
    version = expected_version + len(events)
    if version > 2**63 - 1:
        raise OverflowError("Event stream version exceeds signed bigint")
    return version


def version_conflict() -> Error:
    return Error.conflict(
        "event_stream_version_conflict", "Поток событий изменён другим участником"
    )


def event_already_recorded() -> Error:
    return Error.conflict(
        "event_already_recorded", "Событие с таким идентификатором уже сохранено"
    )
