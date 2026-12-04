from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

import aioboto3
from botocore.exceptions import BotoCoreError, ClientError

from infrastructure.settings import settings

MAX_AUDIO_BYTES = 8 * 1024 * 1024


class AudioStorageError(Exception):
    pass


class AudioStorage:
    def __init__(self, endpoint: str, bucket: str, access: str, secret: str) -> None:
        self._session = aioboto3.Session()
        self._endpoint = endpoint
        self._access = access
        self._secret = secret
        self._bucket = bucket

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[Any]:
        async with self._session.client(
            "s3",
            endpoint_url=self._endpoint,
            aws_access_key_id=self._access,
            aws_secret_access_key=self._secret,
        ) as client:
            yield client

    async def put(self, intake_id: UUID, content: bytes) -> None:
        try:
            async with self._client() as client:
                await client.put_object(
                    Bucket=self._bucket,
                    Key=f"intakes/{intake_id}",
                    Body=content,
                    ContentType="application/octet-stream",
                )
        except BotoCoreError, ClientError:
            raise AudioStorageError from None

    async def get(self, intake_id: UUID) -> bytes:
        try:
            async with self._client() as client:
                response = await client.get_object(
                    Bucket=self._bucket, Key=f"intakes/{intake_id}"
                )
                stream = response["Body"]
                async with stream:
                    audio = bytearray()
                    async for chunk in stream.iter_chunks(65_536):
                        if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
                            raise AudioStorageError
                        audio.extend(chunk)
                    if not audio:
                        raise AudioStorageError
                    return bytes(audio)
        except BotoCoreError, ClientError:
            raise AudioStorageError from None

    async def delete(self, intake_id: UUID) -> None:
        try:
            async with self._client() as client:
                await client.delete_object(
                    Bucket=self._bucket, Key=f"intakes/{intake_id}"
                )
        except BotoCoreError, ClientError:
            raise AudioStorageError from None


def configured_audio_storage() -> AudioStorage | None:
    endpoint = settings.support_audio_s3_endpoint
    if not endpoint:
        return None
    access_file = settings.support_audio_s3_access_file
    secret_file = settings.support_audio_s3_secret_file
    if not access_file or not secret_file:
        raise RuntimeError("Support voice intake requires S3 credentials")
    access, secret = (
        Path(access_file).read_text().strip(),
        Path(secret_file).read_text().strip(),
    )
    if not access or not secret:
        raise RuntimeError("Support audio credentials are empty")
    return AudioStorage(endpoint, settings.support_audio_s3_bucket, access, secret)
