import argparse
import asyncio
import logging
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.application.commands import (
    ChangeUserRoleCommand,
    ChangeUserRoleCommandHandler,
    RegisterUserCommand,
    RegisterUserCommandHandler,
)
from core.container import Container, build_container, resolve, resources
from core.domain.role import Role
from core.domain.value_objects.email import Email
from core.domain.value_objects.user_id import UserId
from infrastructure.db.unit_of_work import SqlIdentityUnitOfWork
from infrastructure.security.password_hasher import BcryptPasswordHasher
from settings import settings

logger = logging.getLogger(__name__)


async def seed_admin_user(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    admin_email: str,
    admin_password: str,
    hasher: BcryptPasswordHasher,
) -> None:
    """Гарантирует существование ровно одного admin-пользователя через
    настоящие command handlers (ADR 0001, issue #207) — без прямых записей
    в репозиторий identity/role.

    Идемпотентно: пользователь, уже имеющий `role=ADMIN` для `admin_email`,
    — no-op. Пользователь, который существует, но ещё не ADMIN (предыдущий
    частичный прогон), промоутится без повторной регистрации, поскольку
    уникальность email её бы отклонила.
    """
    async with session_factory() as session:
        uow = SqlIdentityUnitOfWork(session)
        email_result = Email.create(admin_email)
        if email_result.is_err:
            raise RuntimeError(
                f"identity-bootstrap: invalid admin email: "
                f"{email_result.error.description}"
            )
        email = email_result.value

        existing = await uow.users.get_by_email(email)
        if existing is not None and existing.role == Role.ADMIN:
            logger.info("identity-bootstrap: admin user already seeded; skipping")
            return

        if existing is None:
            register_result = await RegisterUserCommandHandler(uow, hasher).execute(
                RegisterUserCommand(admin_email, admin_password)
            )
            if register_result.is_err:
                raise RuntimeError(
                    f"identity-bootstrap: failed to register admin user: "
                    f"{register_result.error.description}"
                )
            target_user_id = UserId.create(register_result.value.id)
        else:
            target_user_id = existing.id

        change_role_result = await ChangeUserRoleCommandHandler(uow).execute(
            ChangeUserRoleCommand(target_user_id=target_user_id, role=Role.ADMIN)
        )
        if change_role_result.is_err:
            raise RuntimeError(
                f"identity-bootstrap: failed to promote admin user: "
                f"{change_role_result.error.description}"
            )
    logger.info("identity-bootstrap: admin user seeded")


async def seed_configured_admin(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    admin_email = graph.config.admin_email()
    admin_password = graph.config.admin_password()
    if not admin_email:
        raise RuntimeError("ADMIN_EMAIL must be configured")
    if not admin_password:
        raise RuntimeError("ADMIN_PASSWORD must be configured")

    async with resources(graph.engine, graph.sessionmaker):
        sessions = await resolve(graph.sessionmaker)
        await seed_admin_user(
            sessions,
            admin_email=admin_email,
            admin_password=admin_password,
            hasher=graph.hasher(),
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply Identity migrations and seed the administrator"
    )
    parser.add_argument("--seed-only", action="store_true")
    args = parser.parse_args()
    if not settings.identity_database_url:
        raise RuntimeError("IDENTITY_DATABASE_URL must be configured")
    if not args.seed_only:
        alembic_ini = (
            Path(__file__).resolve().parents[1] / "infrastructure/db/alembic.ini"
        )
        command.upgrade(Config(str(alembic_ini)), "head")
    if os.environ.get("SKIP_SEED") != "true":
        asyncio.run(seed_configured_admin())


if __name__ == "__main__":
    main()
