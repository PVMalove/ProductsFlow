from abc import ABC, abstractmethod
from collections.abc import Iterable

from kernel_domain.domain_event import DomainEvent
from kernel_domain.entity import Entity


class EventSourcedAggregate[TId, TEvent: DomainEvent](Entity[TId], ABC):
    """Track persisted history and pending changes independently of outbox events."""

    def __init__(self, id: TId) -> None:
        super().__init__(id)
        self._version = 0
        self._expected_version = 0
        self._changes: list[TEvent] = []

    @property
    def version(self) -> int:
        return self._version

    @property
    def expected_version(self) -> int:
        return self._expected_version

    @property
    def changes(self) -> tuple[TEvent, ...]:
        return tuple(self._changes)

    def accept_changes(self, persisted_version: int) -> None:
        if persisted_version != self._version:
            raise ValueError("The persisted version differs from the aggregate version")
        self._expected_version = persisted_version
        self._changes.clear()
        self.pull_events()

    def _raise(self, event: TEvent, *, publish_to_outbox: bool = True) -> None:
        self._apply(event)
        self._version += 1
        self._changes.append(event)
        if publish_to_outbox:
            self.add_domain_event(event)

    def _replay(self, history: Iterable[TEvent]) -> None:
        if self._changes:
            raise RuntimeError("Cannot replay history while changes are pending")
        for event in history:
            self._apply(event)
            self._version += 1
        self._expected_version = self._version

    @abstractmethod
    def _apply(self, event: TEvent) -> None:
        """Apply one event to the aggregate state."""
