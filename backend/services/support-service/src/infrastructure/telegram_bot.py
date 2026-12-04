import re

import httpx

from infrastructure.audio.storage import MAX_AUDIO_BYTES

_TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,128}")
_FILE_SEGMENT = re.compile(r"[A-Za-z0-9_.-]{1,100}")


class TelegramBotError(Exception):
    pass


class TelegramBot:
    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        if not _TOKEN.fullmatch(token):
            raise ValueError("Invalid Telegram bot token")
        self._http = http
        self._bot = f"https://api.telegram.org/bot{token}"
        self._files = f"https://api.telegram.org/file/bot{token}"

    async def get(self, file_id: str) -> bytes:
        try:
            response = await self._http.post(
                self._bot + "/getFile", json={"file_id": file_id}
            )
            response.raise_for_status()
            result = response.json()
            if result.get("ok") is not True:
                raise TelegramBotError
            path = result["result"]["file_path"]
            if not isinstance(path, str) or any(
                segment in {".", ".."} or not _FILE_SEGMENT.fullmatch(segment)
                for segment in path.split("/")
            ):
                raise TelegramBotError
            audio = bytearray()
            async with self._http.stream("GET", self._files + "/" + path) as download:
                download.raise_for_status()
                async for chunk in download.aiter_bytes():
                    if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
                        raise TelegramBotError
                    audio.extend(chunk)
            if not audio:
                raise TelegramBotError
            return bytes(audio)
        except httpx.HTTPError, AttributeError, KeyError, ValueError, TypeError:
            raise TelegramBotError from None

    async def notify(self, chat_id: int, text: str) -> None:
        try:
            response = await self._http.post(
                self._bot + "/sendMessage", json={"chat_id": chat_id, "text": text}
            )
            response.raise_for_status()
            if response.json().get("ok") is not True:
                raise TelegramBotError
        except httpx.HTTPError, AttributeError, ValueError:
            raise TelegramBotError from None
