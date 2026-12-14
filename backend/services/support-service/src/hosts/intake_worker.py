import asyncio
import logging
from time import monotonic, perf_counter

from dependency_injector import providers
from observability_core.metrics import configure_metrics
from observability_core.tracing import configure_tracing
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from core.container import Container, build_container, resolve, resources
from infrastructure.audio.storage import AudioStorageError
from infrastructure.audio.transcription import TranscriptionUnavailable, Whisper
from infrastructure.db.intakes import (
    claim_voice,
    clean_audio,
    expire_uploads,
    finish_voice,
)
from infrastructure.settings import settings
from infrastructure.telegram_bot import TelegramBot, TelegramBotError
from infrastructure.worker_metrics import record_voice

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    graph = container if container is not None else build_container(settings)
    if not graph.config.support_database_url().strip():
        raise RuntimeError("SUPPORT_DATABASE_URL must be configured")
    configure_tracing("support-intake-worker")
    configure_metrics("support-intake-worker")
    token_file = graph.config.support_telegram_bot_token_file()
    group: list[providers.Resource] = [
        graph.engine,
        graph.sessionmaker,
        graph.audio_storage,
        graph.intake_redis,
        graph.whisper_http,
    ]
    if token_file:
        # Telegram authenticates using a token in the URL.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        group.append(graph.intake_telegram_http)
    async with resources(*group):
        sessions = await resolve(graph.sessionmaker)
        storage = await resolve(graph.audio_storage)
        redis = await resolve(graph.intake_redis)
        whisper = Whisper(await resolve(graph.whisper_http))
        telegram: TelegramBot | None = None
        if token_file:
            telegram = await resolve(graph.intake_telegram_bot)
        next_expiry = 0.0
        while True:
            try:
                if monotonic() >= next_expiry:
                    await expire_uploads(sessions)
                    next_expiry = monotonic() + 60
                if storage is not None:
                    await clean_audio(sessions, storage)
                work = await claim_voice(sessions)
                if work is None:
                    if redis is None:
                        await asyncio.sleep(0.5)
                    else:
                        await redis.xread(
                            {graph.config.support_intake_stream(): "$"},
                            block=500,
                            count=8,
                        )
                    continue
                started = perf_counter()
                retry = False
                transcript = None
                if work.attempts > 3:
                    retry = True
                else:
                    try:
                        if not graph.config.support_whisper_url():
                            raise TranscriptionUnavailable
                        async with asyncio.timeout(150):
                            if work.telegram_file_id:
                                if telegram is None:
                                    raise TelegramBotError
                                audio = await telegram.get(work.telegram_file_id)
                            elif storage is not None:
                                audio = await storage.get(work.intake_id)
                            else:
                                raise AudioStorageError
                            transcript = await whisper.transcribe(audio)
                    except (
                        AudioStorageError,
                        TelegramBotError,
                        TranscriptionUnavailable,
                        TimeoutError,
                    ):
                        retry = True
                applied = await finish_voice(sessions, work, transcript, retry=retry)
                if applied:
                    record_voice(
                        success=transcript is not None and not retry,
                        elapsed_ms=(perf_counter() - started) * 1000,
                    )
            except (SQLAlchemyError, RedisError) as error:
                logger.warning("Support intake worker retry (%s)", type(error).__name__)
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
