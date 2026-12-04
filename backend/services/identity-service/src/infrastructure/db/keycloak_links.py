from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from infrastructure.db.entity_configurations.models import KeycloakProfileLinkModel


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
