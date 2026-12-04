import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


class BoardSignals:
    def __init__(self, redis: Redis, channel: str) -> None:
        self._redis = redis
        self._channel = channel
        self._subscribers: set[asyncio.Event] = set()
        self._ready = False

    async def changed(self) -> None:
        try:
            async with asyncio.timeout(1):
                await self._redis.publish(self._channel, "changed")
        except RedisError, TimeoutError:
            logger.warning("Support board notification delivery unavailable")

    async def listen(self) -> None:
        while True:
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.subscribe(self._channel)
                    async for message in pubsub.listen():
                        if message["type"] == "subscribe":
                            self._ready = True
                        if message["type"] == "message":
                            for subscriber in self._subscribers:
                                subscriber.set()
            except RedisError:
                logger.warning("Support board subscription reconnecting")
            finally:
                self._ready = False
            await asyncio.sleep(1)

    @contextmanager
    def subscription(self) -> Iterator[asyncio.Event | None]:
        if not self._ready or len(self._subscribers) >= 200:
            yield None
            return
        subscriber = asyncio.Event()
        self._subscribers.add(subscriber)
        try:
            yield subscriber
        finally:
            self._subscribers.remove(subscriber)
