import asyncio
import logging
from contextlib import AsyncExitStack
from pathlib import Path
from time import monotonic

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from infrastructure.audio.storage import AudioStorageError, configured_audio_storage
from infrastructure.audio.telegram import TelegramAudio, TelegramAudioError
from infrastructure.audio.transcription import TranscriptionUnavailable, Whisper
from infrastructure.board_signals import BoardSignals
from infrastructure.db.engine import build_engine
from infrastructure.db.intakes import claim, clean_audio, expire_uploads, finish
from infrastructure.settings import settings

logger = logging.getLogger(__name__)


async def main() -> None:
    engine = build_engine(settings.support_database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    storage = configured_audio_storage()
    async with AsyncExitStack() as resources:
        resources.push_async_callback(engine.dispose)
        redis = None
        board = None
        if settings.support_redis_url:
            redis = Redis.from_url(
                settings.support_redis_url, socket_connect_timeout=2, socket_timeout=3
            )
            resources.push_async_callback(redis.aclose)
            board = BoardSignals(redis, settings.support_board_channel)
        http = await resources.enter_async_context(
            httpx.AsyncClient(base_url=settings.support_whisper_url, timeout=140)
        )
        whisper = Whisper(http)
        telegram = None
        if settings.support_telegram_bot_token_file:
            # Telegram authenticates using a token in the URL.
            logging.getLogger("httpx").setLevel(logging.WARNING)
            telegram_http = await resources.enter_async_context(
                httpx.AsyncClient(timeout=15)
            )
            telegram = TelegramAudio(
                telegram_http,
                Path(settings.support_telegram_bot_token_file).read_text().strip(),
            )
        next_expiry = 0.0
        while True:
            try:
                if monotonic() >= next_expiry:
                    await expire_uploads(sessions)
                    next_expiry = monotonic() + 60
                if storage is not None:
                    await clean_audio(sessions, storage)
                work = await claim(sessions)
                if work is None:
                    if redis is None:
                        await asyncio.sleep(0.5)
                    else:
                        await redis.xread(
                            {settings.support_intake_stream: "$"}, block=500, count=8
                        )
                    continue
                retry = False
                transcript = work.body
                if work.is_voice and work.attempts > 3:
                    retry = True
                elif work.is_voice:
                    try:
                        if not settings.support_whisper_url:
                            raise TranscriptionUnavailable
                        async with asyncio.timeout(150):
                            if work.telegram_file_id:
                                if telegram is None:
                                    raise TelegramAudioError
                                audio = await telegram.get(work.telegram_file_id)
                            elif storage is not None:
                                audio = await storage.get(work.intake_id)
                            else:
                                raise AudioStorageError
                            transcript = await whisper.transcribe(audio)
                    except (
                        AudioStorageError,
                        TelegramAudioError,
                        TranscriptionUnavailable,
                        TimeoutError,
                    ):
                        retry = True
                if (
                    await finish(sessions, work, transcript, retry=retry)
                    and board is not None
                ):
                    await board.changed()
            except (SQLAlchemyError, RedisError) as error:
                logger.warning("Support intake worker retry (%s)", type(error).__name__)
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
