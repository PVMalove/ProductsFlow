import json
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, kw_only=True)
class Command:
    """A command envelope with identifiers needed for reliable processing."""

    command_id: uuid.UUID
    command_type: str
    causation_id: uuid.UUID
    correlation_id: str
    payload: dict[str, Any]

    def to_payload(self) -> dict[str, Any]:
        """Returns the stable JSON envelope sent to the command owner."""
        return {
            "command_id": str(self.command_id),
            "command_type": self.command_type,
            "causation_id": str(self.causation_id),
            "correlation_id": self.correlation_id,
            "payload": self.payload,
        }

    def serialize(self) -> bytes:
        if not isinstance(self.payload, dict):
            raise ValueError("Command payload must be an object")
        return json.dumps(self.to_payload(), allow_nan=False).encode()

    @classmethod
    def parse(
        cls, body: bytes, message_id: str | None, message_type: str | None
    ) -> Command:
        """Decode a wire envelope and verify its broker properties."""
        try:
            raw_payload = json.loads(body)
            if not isinstance(raw_payload, dict):
                raise ValueError("command body must be an object")
            command_id = uuid.UUID(raw_payload["command_id"])
            command_type = raw_payload["command_type"]
            correlation_id = raw_payload["correlation_id"]
            payload = raw_payload["payload"]
            causation_id_value = raw_payload["causation_id"]
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("invalid command envelope") from error

        if (
            not isinstance(command_type, str)
            or not isinstance(correlation_id, str)
            or not isinstance(payload, dict)
            or not isinstance(causation_id_value, str)
        ):
            raise ValueError("invalid command envelope")
        if message_id != str(command_id) or message_type != command_type:
            raise ValueError("command AMQP properties do not match its envelope")

        try:
            causation_id = uuid.UUID(causation_id_value)
        except ValueError as error:
            raise ValueError("invalid command causation_id") from error
        return cls(
            command_id=command_id,
            command_type=command_type,
            causation_id=causation_id,
            correlation_id=correlation_id,
            payload=payload,
        )
