from dataclasses import dataclass
from uuid import UUID

from kernel_domain.errors import Error
from kernel_domain.result import Result

from contracts.intake import IntakeView
from core.application.ports import IntakePort


@dataclass(frozen=True, slots=True)
class AcceptSupportIntakeCommand:
    author_id: UUID
    request_key: UUID
    subject: str
    body: str | None = None
    audio: bytes | None = None


def validate_intake_identity(
    author_id: UUID, request_key: UUID, subject: str
) -> Error | None:
    if (
        not author_id.int
        or not request_key.int
        or not 0 < len(subject) <= 200
        or "\x00" in subject
    ):
        return Error.validation("invalid_intake", "Некорректное обращение")
    return None


class AcceptSupportIntakeCommandHandler:
    def __init__(self, intakes: IntakePort) -> None:
        self._intakes = intakes

    async def execute(self, command: AcceptSupportIntakeCommand) -> Result[IntakeView]:
        subject = command.subject.strip()
        error = validate_intake_identity(
            command.author_id, command.request_key, subject
        )
        if error is not None:
            return Result[IntakeView].fail(error)
        body = command.body.strip() if command.body is not None else None
        if command.audio is None:
            if not body or len(body) > 10_000 or "\x00" in body:
                return Result[IntakeView].fail(
                    Error.validation("invalid_intake", "Текст обращения пуст")
                )
        elif body is not None or not command.audio:
            return Result[IntakeView].fail(
                Error.validation("invalid_intake", "Передайте текст или аудио")
            )
        return await self._intakes.accept(
            author_id=command.author_id,
            request_key=command.request_key,
            subject=subject,
            body=body,
            audio=command.audio,
        )
