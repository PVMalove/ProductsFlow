import json
from uuid import uuid4

import pytest

from core.application.owner_lifecycle import OwnerLifecycleEvent, parse_owner_lifecycle


@pytest.mark.parametrize(
    ("kind", "fields", "role", "is_active"),
    [
        ("registered", {}, "user", True),
        ("registered", {"is_active": False}, "user", False),
        ("activated", {"is_active": False}, None, True),
        ("deactivated", {"is_active": True}, None, False),
        ("deleted", {"is_active": True}, None, False),
        ("role_changed", {"new_role": "admin"}, "admin", None),
    ],
)
def test_normalizes_identity_events(
    kind: str, fields: dict[str, object], role: str | None, is_active: bool | None
) -> None:
    user_id = uuid4()
    body = json.dumps({"id": str(user_id), **fields}).encode()
    assert parse_owner_lifecycle(f"user.{kind}.v1", "12", body) == (
        OwnerLifecycleEvent(user_id, 12, role, is_active)
    )


@pytest.mark.parametrize("version", [None, "", "0", "-1", "1.0", "١", str(2**63)])
def test_rejects_invalid_outbox_versions(version: str | None) -> None:
    with pytest.raises(ValueError, match="outbox version"):
        parse_owner_lifecycle(
            "user.registered.v1",
            version,
            json.dumps({"user_id": str(uuid4())}).encode(),
        )


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b"[]",
        b"{}",
        b" " * 65537,
        b'{"id":"00000000-0000-0000-0000-000000000000"}',
    ],
    ids=["invalid-json", "array", "missing-user", "oversized", "nil-user"],
)
def test_rejects_invalid_identity_payloads(body: bytes) -> None:
    with pytest.raises(ValueError, match="(?i)owner lifecycle"):
        parse_owner_lifecycle("user.deleted.v1", "1", body)


def test_rejects_unsupported_event_and_invalid_partial_fields() -> None:
    user_id = str(uuid4())
    with pytest.raises(ValueError, match="event type"):
        parse_owner_lifecycle("user.activated.v2", "1", b"{}")
    with pytest.raises(ValueError, match="must contain role"):
        parse_owner_lifecycle(
            "user.role_changed.v1", "1", json.dumps({"id": user_id}).encode()
        )
    with pytest.raises(ValueError, match="role must be"):
        parse_owner_lifecycle(
            "user.role_changed.v1",
            "1",
            json.dumps({"id": user_id, "role": " "}).encode(),
        )
    with pytest.raises(ValueError, match="is_active must be boolean"):
        parse_owner_lifecycle(
            "user.registered.v1",
            "1",
            json.dumps({"id": user_id, "is_active": 1}).encode(),
        )
