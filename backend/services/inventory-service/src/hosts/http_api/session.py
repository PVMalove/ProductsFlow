from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

from infrastructure.db.engine import build_engine


def build_sessionmaker(database_url: str) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(build_engine(database_url), expire_on_commit=False)


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session


async def get_read_session(
    request: Request, primary: Annotated[AsyncSession, Depends(get_db_session)]
) -> AsyncIterator[AsyncSession]:
    replica: async_sessionmaker[AsyncSession] | None = getattr(
        request.app.state, "read_sessionmaker", None
    )
    if replica is None:
        yield primary
    else:
        async with replica() as session:
            yield session


ReadSessionDI = Annotated[AsyncSession, Depends(get_read_session)]


DbSessionDI = Annotated[AsyncSession, Depends(get_db_session)]
