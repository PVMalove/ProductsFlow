"""Operator command for linking a verified Keycloak account to a domain profile."""

import argparse
import asyncio
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from core.container import Container, build_container, resolve, resources
from infrastructure.db.keycloak_links import bind_profile
from settings import settings


async def run(user_id: UUID, subject: UUID, container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    issuer = graph.config.identity_profile_keycloak_issuer()
    if not issuer or not user_id.int or not subject.int:
        raise ValueError("A configured issuer and nonzero IDs are required")
    async with resources(graph.engine, graph.sessionmaker):
        sessions = await resolve(graph.sessionmaker)
        async with sessions.begin() as session:
            await bind_profile(session, issuer, subject, user_id)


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
