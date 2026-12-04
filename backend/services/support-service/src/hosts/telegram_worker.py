import asyncio
import logging
from contextlib import AsyncExitStack
from pathlib import Path
from time import monotonic

import httpx
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.board_signals import BoardSignals
from infrastructure.db import telegram_receipts
from infrastructure.db.engine import build_engine
from infrastructure.db.telegram import process_update, prune_updates
from infrastructure.settings import settings
from infrastructure.telegram_bot import TelegramBot, TelegramBotError

logger = logging.getLogger(__name__)


async def dispatch_receipt(
    sessions: async_sessionmaker[AsyncSession], bot: TelegramBot
) -> bool:
    receipt = await telegram_receipts.claim(sessions)
    if receipt is None:
        return False
    delivered = True
    if await telegram_receipts.is_current_recipient(sessions, receipt):
        text = (
            f"Создано обращение {receipt.ticket_id}."
            if receipt.ticket_id is not None
            else "Обращение не удалось создать. Попробуйте отправить его ещё раз."
        )
        try:
            async with asyncio.timeout(20):
                await bot.notify(receipt.chat_id, text)
        except TelegramBotError, TimeoutError:
            delivered = False
    await telegram_receipts.finish(sessions, receipt, delivered=delivered)
    return True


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
        bot = None
        if settings.support_telegram_bot_token_file:
            logging.getLogger("httpx").setLevel(logging.WARNING)
            client = await resources.enter_async_context(
                httpx.AsyncClient(timeout=15, trust_env=False)
            )
            bot = TelegramBot(
                client,
                Path(settings.support_telegram_bot_token_file).read_text().strip(),
            )
        next_prune = 0.0
        while True:
            try:
                if monotonic() >= next_prune:
                    await prune_updates(sessions)
                    next_prune = monotonic() + 3600
                processed, changed = await process_update(sessions)
                if changed and board is not None:
                    await board.changed()
                notified = bot is not None and await dispatch_receipt(sessions, bot)
                if not processed and not notified:
                    await asyncio.sleep(0.5)
            except SQLAlchemyError as error:
                logger.warning(
                    "Telegram inbox processing retry (%s)", type(error).__name__
                )
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
