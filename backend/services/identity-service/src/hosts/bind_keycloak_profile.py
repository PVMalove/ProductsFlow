"""Operator command for linking a verified Keycloak account to a domain profile."""

import argparse
import asyncio
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from infrastructure.db.engine import build_engine
from infrastructure.db.keycloak_links import bind_profile
from settings import settings


async def run(user_id: UUID, subject: UUID) -> None:
    issuer = settings.identity_profile_keycloak_issuer
    if not issuer or not user_id.int or not subject.int:
        raise ValueError("A configured issuer and nonzero IDs are required")
    engine = build_engine(settings.identity_database_url)
    try:
        sessions = async_sessionmaker(engine)
        async with sessions.begin() as session:
            await bind_profile(session, issuer, subject, user_id)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", required=True, type=UUID)
    parser.add_argument("--subject", required=True, type=UUID)
    args = parser.parse_args()
    try:
        asyncio.run(run(args.user_id, args.subject))
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    except IntegrityError:
        parser.exit(1, "ProductsFlow profile does not exist\n")


if __name__ == "__main__":
    main()
