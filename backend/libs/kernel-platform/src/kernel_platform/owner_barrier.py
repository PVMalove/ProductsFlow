"""Authenticated delivery of Catalog's owner write barrier."""

import base64
import binascii
import hmac
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

REQUEST_EVENT = "identity.catalog.owner_barrier_requested.v1"
CONFIRMATION_EVENT = "catalog.owner_write_barrier_committed.v1"
REQUEST_QUEUE = "catalog.owner-barrier-requests"
CONFIRMATION_QUEUE = "identity.catalog-barrier-events"
_PURPOSE = b"productsflow/catalog/owner-write-barrier/v1"
_MAX_VERSION = 2**63 - 1


@dataclass(frozen=True)
class OwnerBarrier:
    user_id: UUID
    operation_id: UUID
    identity_version: int

    def __post_init__(self) -> None:
        if (
            not self.user_id.int
            or not self.operation_id.int
            or type(self.identity_version) is not int
            or not 0 < self.identity_version <= _MAX_VERSION
        ):
            raise ValueError("Invalid owner barrier")


class OwnerBarrierProof:
    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("Owner barrier requires a 32-byte key")
        self._key = key

    @classmethod
    def from_file(cls, path: str) -> OwnerBarrierProof:
        try:
            return cls(base64.b64decode(Path(path).read_bytes().strip(), validate=True))
        except binascii.Error, OSError:
            raise ValueError("Invalid owner barrier key file") from None

    def _digest(self, barrier: OwnerBarrier) -> bytes:
        message = (
            _PURPOSE
            + barrier.user_id.bytes
            + barrier.operation_id.bytes
            + barrier.identity_version.to_bytes(8, "big")
        )
        return hmac.digest(self._key, message, "sha256")

    def sign(self, barrier: OwnerBarrier) -> str:
        return base64.b64encode(self._digest(barrier)).decode("ascii")

    def verify(self, barrier: OwnerBarrier, signature: str) -> bool:
        if len(signature) != 44:
            return False
        try:
            decoded = base64.b64decode(signature, validate=True)
        except binascii.Error, ValueError:
            return False
        return hmac.compare_digest(self._digest(barrier), decoded)
