from uuid import UUID, uuid4

from kernel_domain.entity import Entity
from kernel_domain.result import Result

from core.domain.errors import IdentityErrors
from core.domain.events.user_domain_event import (
    Activated,
    Deactivated,
    Deleted,
    PasswordChanged,
    RoleChanged,
    UserRegistered,
)
from core.domain.role import Role
from core.domain.value_objects.email import Email
from core.domain.value_objects.user_id import UserId


class User(Entity[UserId]):
    """Агрегат учётной записи (ADR TD-01 Фаза 1). Не видит plaintext-пароль
    и не занимается хешированием — `password_hash` приходит уже вычисленным
    от вызывающего слоя (`PasswordHasher`-порт). Стойкость исходного пароля
    проверяется раньше, доменным VO `RawPassword`, не здесь — `password_hash`
    как таковой не несёт признаков, по которым эту стойкость можно было бы
    осмысленно перепроверить."""

    def __init__(
        self,
        id: UserId,
        *,
        email: Email,
        password_hash: str,
        role: Role,
        is_active: bool,
        is_deleted: bool = False,
        pending_reactivation_id: UUID | None = None,
    ) -> None:
        super().__init__(id)
        if is_active and is_deleted:
            raise ValueError("deleted user cannot be active")
        if pending_reactivation_id is not None and (is_active or is_deleted):
            raise ValueError("Only an inactive account can have a pending reactivation")
        self.email = email
        self.password_hash = password_hash
        self.role = role
        self.is_active = is_active
        self.is_deleted = is_deleted
        self.pending_reactivation_id = pending_reactivation_id

    @classmethod
    def register(cls, email: Email, password_hash: str) -> Result["User"]:
        user = cls(
            UserId.new_id(),
            email=email,
            password_hash=password_hash,
            role=Role.USER,
            is_active=True,
        )
        user.add_domain_event(UserRegistered(user_id=user.id, email=email))
        return Result[User].ok(user)

    @classmethod
    def reconstitute(
        cls,
        id: UserId,
        *,
        email: Email,
        password_hash: str,
        role: Role,
        is_active: bool,
        is_deleted: bool = False,
        pending_reactivation_id: UUID | None = None,
    ) -> "User":
        return cls(
            id,
            email=email,
            password_hash=password_hash,
            role=role,
            is_active=is_active,
            is_deleted=is_deleted,
            pending_reactivation_id=pending_reactivation_id,
        )

    def change_password(self, new_password_hash: str) -> Result[None]:
        if not self.is_active:
            return Result[None].fail(IdentityErrors.user_deactivated())

        self.password_hash = new_password_hash
        self.add_domain_event(PasswordChanged(user_id=self.id))
        return Result[None].ok(None)

    def deactivate(self) -> Result[None]:
        if self.pending_reactivation_id is not None:
            return Result[None].fail(IdentityErrors.reactivation_pending())
        if not self.is_active:
            return Result[None].fail(IdentityErrors.already_deactivated())

        self.is_active = False
        self.add_domain_event(Deactivated(user_id=self.id))
        return Result[None].ok(None)

    def request_reactivation(self) -> Result[UUID]:
        if self.is_deleted:
            return Result[UUID].fail(IdentityErrors.user_deleted())
        if self.is_active:
            return Result[UUID].fail(IdentityErrors.already_active())
        if self.pending_reactivation_id is None:
            self.pending_reactivation_id = uuid4()
        return Result[UUID].ok(self.pending_reactivation_id)

    def confirm_reactivation(self, operation_id: UUID) -> bool:
        if (
            self.pending_reactivation_id != operation_id
            or self.is_active
            or self.is_deleted
        ):
            return False
        self.pending_reactivation_id = None
        self.is_active = True
        self.add_domain_event(Activated(user_id=self.id, operation_id=operation_id))
        return True

    def activate(self) -> Result[None]:
        if self.pending_reactivation_id is not None:
            return Result[None].fail(IdentityErrors.reactivation_pending())
        if self.is_deleted:
            return Result[None].fail(IdentityErrors.user_deleted())
        if self.is_active:
            return Result[None].fail(IdentityErrors.already_active())

        self.is_active = True
        self.add_domain_event(Activated(user_id=self.id))
        return Result[None].ok(None)

    def delete(self) -> Result[None]:
        """Заменяет эту учётную запись анонимизированным терминальным
        tombstone (ADR 0007). Старый email освобождается для новой
        регистрации — удаление легитимный исход identity-домена, не
        замаскированная деактивация — а `is_deleted` навсегда блокирует
        реактивацию."""
        if self.is_deleted:
            return Result[None].fail(IdentityErrors.already_deleted())

        if self.pending_reactivation_id is not None:
            return Result[None].fail(IdentityErrors.reactivation_pending())

        anonymized_email = Email.create(f"deleted-{self.id.value}@tombstone.invalid")
        assert anonymized_email.is_ok, "generated tombstone email must be valid"
        self.email = anonymized_email.value
        self.password_hash = "!deleted-account!"
        self.is_active = False
        self.is_deleted = True
        self.add_domain_event(Deleted(user_id=self.id))
        return Result[None].ok(None)

    def change_role(self, role: Role) -> Result[None]:
        if self.role == role:
            return Result[None].fail(IdentityErrors.role_unchanged())

        self.role = role
        self.add_domain_event(
            RoleChanged(user_id=self.id, role=role, is_active=self.is_active)
        )
        return Result[None].ok(None)
