import uuid
from dataclasses import dataclass
from typing import Any

from kernel_domain.domain_event import DomainEvent

from core.domain.events.user_event_type import UserEventType
from core.domain.role import Role
from core.domain.value_objects.email import Email
from core.domain.value_objects.user_id import UserId


@dataclass(frozen=True, kw_only=True)
class UserEvent(DomainEvent):
    """Общий контракт событий агрегата User для transactional outbox."""

    aggregate_type: str = "User"
    user_id: UserId

    def aggregate_id(self) -> uuid.UUID:
        return self.user_id.value

    def to_payload(self) -> dict[str, Any]:
        return {"user_id": str(self.user_id.value)}


@dataclass(frozen=True, kw_only=True)
class UserRegistered(UserEvent):
    event_type: str = UserEventType.REGISTERED.wire_name
    email: Email

    def to_payload(self) -> dict[str, Any]:
        return {**super().to_payload(), "email": self.email.value}


@dataclass(frozen=True, kw_only=True)
class PasswordChanged(UserEvent):
    event_type: str = UserEventType.PASSWORD_CHANGED.wire_name


@dataclass(frozen=True, kw_only=True)
class Deactivated(UserEvent):
    event_type: str = UserEventType.DEACTIVATED.wire_name


@dataclass(frozen=True, kw_only=True)
class Deleted(UserEvent):
    event_type: str = UserEventType.DELETED.wire_name


@dataclass(frozen=True, kw_only=True)
class Activated(UserEvent):
    event_type: str = UserEventType.ACTIVATED.wire_name
    operation_id: uuid.UUID | None = None

    def to_payload(self) -> dict[str, Any]:
        payload = super().to_payload()
        if self.operation_id is not None:
            payload["operation_id"] = str(self.operation_id)
        return payload


@dataclass(frozen=True, kw_only=True)
class RoleChanged(UserEvent):
    event_type: str = UserEventType.ROLE_CHANGED.wire_name
    role: Role
    is_active: bool | None = None

    def to_payload(self) -> dict[str, Any]:
        payload = {**super().to_payload(), "role": self.role.value}
        if self.is_active is not None:
            payload["is_active"] = self.is_active
        return payload
