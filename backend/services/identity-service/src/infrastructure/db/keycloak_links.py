from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.entity_configurations.models import (
    KeycloakProfileLinkModel,
    KeycloakSyncJobModel,
)


async def find_profile_id(
    session: AsyncSession, issuer: str, subject: UUID
) -> UUID | None:
    return await session.scalar(
        select(KeycloakProfileLinkModel.user_id).where(
            KeycloakProfileLinkModel.issuer == issuer,
            KeycloakProfileLinkModel.subject == subject,
        )
    )


async def bind_profile(
    session: AsyncSession, issuer: str, subject: UUID, user_id: UUID
) -> None:
    await session.execute(
        insert(KeycloakProfileLinkModel)
        .values(issuer=issuer, subject=subject, user_id=user_id)
        .on_conflict_do_nothing()
    )
    if await find_profile_id(session, issuer, subject) != user_id:
        raise ValueError("Keycloak account or profile is already linked")


async def enqueue_keycloak_sync(
    session: AsyncSession,
    user_id: UUID,
    *,
    enabled: bool,
    only_if_historical: bool = False,
) -> bool:
    link = await session.get(KeycloakProfileLinkModel, user_id)
    if link is None:
        return False
    queued = await session.scalar(
        insert(KeycloakSyncJobModel)
        .values(user_id=user_id, desired_enabled=enabled, revoke_pending=not enabled)
        .on_conflict_do_update(
            index_elements=[KeycloakSyncJobModel.user_id],
            set_={
                "desired_enabled": enabled,
                "revoke_pending": KeycloakSyncJobModel.revoke_pending | (not enabled),
                "attempts": 0,
                "next_attempt_at": func.now(),
                "completed_at": None,
                "last_failure": None,
            },
            where=(
                KeycloakSyncJobModel.completed_at.is_not(None)
                & KeycloakSyncJobModel.desired_enabled.is_(True)
                if only_if_historical
                else None
            ),
        )
        .returning(KeycloakSyncJobModel.user_id)
    )
    return queued is not None
