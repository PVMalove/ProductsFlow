import asyncio
import logging
from time import monotonic

from dependency_injector import providers
from observability_core.metrics import configure_metrics
from observability_core.tracing import configure_tracing
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.container import Container, build_container, resolve, resources
from infrastructure.db import telegram_receipts
from infrastructure.db.telegram import process_update, prune_updates
from infrastructure.settings import settings
from infrastructure.telegram_bot import TelegramBot, TelegramBotError
from infrastructure.worker_metrics import telegram_notifications, telegram_updates

logger = logging.getLogger(__name__)


async def dispatch_receipt(
    sessions: async_sessionmaker[AsyncSession], bot: TelegramBot
) -> bool:
    receipt = await telegram_receipts.claim(sessions)
    if receipt is None:
        return False
    delivered = True
    current = await telegram_receipts.is_current_recipient(sessions, receipt)
    if current:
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
    if current and delivered:
        telegram_notifications.add(1)
    return True


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    if not graph.config.support_database_url().strip():
        raise RuntimeError("SUPPORT_DATABASE_URL must be configured")
    configure_tracing("support-telegram-worker")
    configure_metrics("support-telegram-worker")
    token_file = graph.config.support_telegram_bot_token_file()
    group: list[providers.Resource] = [
        graph.engine,
        graph.sessionmaker,
        graph.redis,
        graph.board_signals,
    ]
    if token_file:
        # Telegram authenticates using a token in the URL.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        group.append(graph.telegram_http)
    async with resources(*group):
        sessions = await resolve(graph.sessionmaker)
        board = await resolve(graph.board_signals)
        bot: TelegramBot | None = None
        if token_file:
            bot = await resolve(graph.telegram_bot)
        next_prune = 0.0
        while True:
            try:
                if monotonic() >= next_prune:
                    await prune_updates(sessions)
                    next_prune = monotonic() + 3600
                processed, changed = await process_update(sessions)
                if processed:
                    telegram_updates.add(1)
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
