from uuid import UUID

from pydantic import BaseModel


class IntakeView(BaseModel):
    id: UUID
    status: str
    ticket_id: UUID | None
    failure_code: str | None
