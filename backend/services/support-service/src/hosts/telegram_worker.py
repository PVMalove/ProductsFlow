import asyncio
import logging
from contextlib import AsyncExitStack
from time import monotonic

from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from infrastructure.board_signals import BoardSignals
from infrastructure.db.engine import build_engine
from infrastructure.db.telegram import process_update, prune_updates
from infrastructure.settings import settings

logger = logging.getLogger(__name__)


async def main() -> None:
    engine = build_engine(settings.support_database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with AsyncExitStack() as resources:
        resources.push_async_callback(engine.dispose)
        board = None
        if settings.support_redis_url:
            redis = Redis.from_url(settings.support_redis_url, socket_connect_timeout=3)
            resources.push_async_callback(redis.aclose)
            board = BoardSignals(redis, settings.support_board_channel)
        next_prune = 0.0
        while True:
            try:
                if monotonic() >= next_prune:
                    await prune_updates(sessions)
                    next_prune = monotonic() + 3600
                processed, changed = await process_update(sessions)
                if changed and board is not None:
                    await board.changed()
                if not processed:
                    await asyncio.sleep(0.5)
            except SQLAlchemyError as error:
                logger.warning(
                    "Telegram inbox processing retry (%s)", type(error).__name__
                )
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
