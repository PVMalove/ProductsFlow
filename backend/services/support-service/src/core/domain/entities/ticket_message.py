import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from kernel_domain.errors import Error
from kernel_domain.result import Result

from core.domain.errors import SupportErrors
from core.domain.value_objects.ticket_id import TicketId

DELETED_MESSAGE_MARKER = "[Сообщение удалено]"


@dataclass(frozen=True, slots=True, kw_only=True)
class TicketMessage:
    """Дочерняя сущность агрегата `Ticket`. Не эмитит собственных доменных
    событий — `Ticket` остаётся единственным источником событий агрегата и
    сам решает, какое событие добавить после успешной мутации `edit()`/
    `delete()`."""

    id: uuid.UUID
    ticket_id: TicketId
    author_id: uuid.UUID | None
    body: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    is_system: bool = False
    is_deleted: bool = False

    def __post_init__(self) -> None:
        if not self.body.strip() or len(self.body.strip()) > 10_000:
            raise ValueError("message body is empty or exceeds 10000 characters")

    @classmethod
    def create(
        cls,
        *,
        id: uuid.UUID,
        ticket_id: TicketId,
        author_id: uuid.UUID | None,
        body: str,
        is_system: bool = False,
    ) -> Result["TicketMessage"]:
        body_result = validate_plaintext(
            body, error=SupportErrors.invalid_body(), maximum=10_000
        )
        if body_result.is_err:
            return Result[TicketMessage].fail(body_result.error)
        return Result[TicketMessage].ok(
            cls(
                id=id,
                ticket_id=ticket_id,
                author_id=author_id,
                body=body_result.value,
                is_system=is_system,
            )
        )

    @classmethod
    def reconstitute(
        cls,
        *,
        id: uuid.UUID,
        ticket_id: TicketId,
        author_id: uuid.UUID | None,
        body: str,
        created_at: datetime,
        is_system: bool,
        is_deleted: bool,
    ) -> "TicketMessage":
        return cls(
            id=id,
            ticket_id=ticket_id,
            author_id=author_id,
            body=body,
            created_at=created_at,
            is_system=is_system,
            is_deleted=is_deleted,
        )

    def edit(self, body: str) -> Result[None]:
        error = self._immutability_error()
        if error is not None:
            return Result[None].fail(error)

        body_result = validate_plaintext(
            body, error=SupportErrors.invalid_body(), maximum=10_000
        )
        if body_result.is_err:
            return Result[None].fail(body_result.error)

        object.__setattr__(self, "body", body_result.value)
        return Result[None].ok(None)

    def delete(self) -> Result[None]:
        error = self._immutability_error()
        if error is not None:
            return Result[None].fail(error)

        object.__setattr__(self, "body", DELETED_MESSAGE_MARKER)
        object.__setattr__(self, "is_deleted", True)
        return Result[None].ok(None)

    def _immutability_error(self) -> Error | None:
        if self.is_system:
            return SupportErrors.message_immutable()
        if self.is_deleted:
            return SupportErrors.message_already_deleted()
        return None


def validate_plaintext(value: str, *, error: Error, maximum: int) -> Result[str]:
    trimmed = value.strip()
    if not trimmed or len(trimmed) > maximum:
        return Result[str].fail(error)
    return Result[str].ok(trimmed)
