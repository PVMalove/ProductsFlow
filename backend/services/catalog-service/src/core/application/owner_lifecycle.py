"""Identity lifecycle contract shared by the two Catalog projections."""

import json
from dataclasses import dataclass
from uuid import UUID

from core.application.ports import (
    OwnerSearchState,
    OwnerSearchStateStore,
    ProductSearchIndexer,
)

SEARCH_OWNER_EVENT_TYPES = frozenset(
    {
        "user.registered.v1",
        "user.activated.v1",
        "user.deactivated.v1",
        "user.deleted.v1",
    }
)
OWNER_EVENT_TYPES = SEARCH_OWNER_EVENT_TYPES | {"user.role_changed.v1"}
MAX_OUTBOX_ID = 2**63 - 1


@dataclass(frozen=True, slots=True)
class OwnerLifecycleEvent:
    user_id: UUID
    version: int
    role: str | None
    is_active: bool | None


def parse_owner_lifecycle(
    event_type: str | None, message_id: str | None, body: bytes
) -> OwnerLifecycleEvent:
    if event_type not in OWNER_EVENT_TYPES:
        raise ValueError("Unsupported owner lifecycle event type")
    if (
        message_id is None
        or len(message_id) > 19
        or not message_id.isascii()
        or not message_id.isdecimal()
        or not 0 < (version := int(message_id)) <= MAX_OUTBOX_ID
    ):
        raise ValueError("Invalid owner lifecycle outbox version")

    if len(body) > 64 * 1024:
        raise ValueError("Owner lifecycle payload exceeds 64 KiB")
    try:
        payload: object = json.loads(body)
    except ValueError, RecursionError:
        raise ValueError("Invalid owner lifecycle JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("Owner lifecycle payload must be an object")

    raw_user_id = payload.get("user_id", payload.get("id"))
    if not isinstance(raw_user_id, str):
        raise ValueError("Invalid owner lifecycle user id")
    try:
        user_id = UUID(raw_user_id)
    except ValueError:
        raise ValueError("Invalid owner lifecycle user id") from None
    if not user_id.int:
        raise ValueError("Invalid owner lifecycle user id")

    role = payload.get("role", payload.get("new_role"))
    if role is not None and (not isinstance(role, str) or not role.strip()):
        raise ValueError("Owner lifecycle role must be a non-empty string")

    is_active = payload.get("is_active")
    if is_active is not None and not isinstance(is_active, bool):
        raise ValueError("Owner lifecycle is_active must be boolean")

    match event_type:
        case "user.registered.v1":
            role = "user" if role is None else role
            is_active = True if is_active is None else is_active
        case "user.activated.v1":
            is_active = True
        case "user.deactivated.v1" | "user.deleted.v1":
            is_active = False
        case "user.role_changed.v1" if role is None:
            raise ValueError("Role-changed event must contain role")

    return OwnerLifecycleEvent(user_id, version, role, is_active)


async def project_owner_search_state(
    event: OwnerLifecycleEvent,
    owner_states: OwnerSearchStateStore,
    indexer: ProductSearchIndexer,
) -> bool:
    if event.is_active is None:
        return False
    state = OwnerSearchState(event.user_id, event.is_active, event.version)
    async with owner_states.apply(state) as applied:
        if applied:
            await indexer.set_owner_active(
                state.user_id,
                is_active=state.is_active,
                owner_version=state.last_applied_outbox_id,
            )
    return applied
