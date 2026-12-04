from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class Profile:
    user_id: UUID
    role: str
    is_active: bool


class ProfileGateway(Protocol):
    async def get_current(self, subject_token: str) -> Profile: ...


class ProfileFailure(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
