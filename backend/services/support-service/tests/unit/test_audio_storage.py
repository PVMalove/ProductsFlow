from uuid import uuid4

import pytest
from aiohttp import web

from infrastructure.audio.storage import (
    MAX_AUDIO_BYTES,
    AudioStorage,
    AudioStorageError,
)


@pytest.mark.parametrize("size", [65_537, 0, MAX_AUDIO_BYTES + 1])
async def test_get_reads_the_bounded_aiobotocore_stream(size: int) -> None:
    content = b"a" * size
    key = uuid4()

    async def get_audio(_request: web.Request) -> web.Response:
        return web.Response(body=content)

    app = web.Application()
    app.router.add_get(f"/support-voice/intakes/{key}", get_audio)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, host="127.0.0.1", port=0).start()
        port = runner.addresses[0][1]
        storage = AudioStorage(
            f"http://127.0.0.1:{port}", "support-voice", "test-key", "test-secret"
        )
        if 0 < size <= MAX_AUDIO_BYTES:
            assert await storage.get(key) == content
        else:
            with pytest.raises(AudioStorageError):
                await storage.get(key)
    finally:
        await runner.cleanup()
