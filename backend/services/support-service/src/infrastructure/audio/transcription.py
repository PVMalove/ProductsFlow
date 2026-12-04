import httpx


class TranscriptionUnavailable(Exception):
    pass


class Whisper:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def transcribe(self, audio: bytes) -> str | None:
        try:
            response = await self._http.post(
                "/transcribe",
                content=audio,
                headers={"Content-Type": "application/octet-stream"},
            )
            if response.status_code == 422:
                return None
            response.raise_for_status()
            text = response.json()["text"]
            if not isinstance(text, str):
                raise ValueError
            normalized = text.strip()
            return normalized if 0 < len(normalized) <= 10_000 else None
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            raise TranscriptionUnavailable from None
