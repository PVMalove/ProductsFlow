from __future__ import annotations

import inspect
import logging
from collections import OrderedDict
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from time import monotonic
from typing import Annotated, Any

import aioboto3
from botocore.exceptions import ClientError
from fastapi import Depends

from infrastructure.settings import settings

logger = logging.getLogger(__name__)


class S3Storage:
    """S3-совместимый адаптер объектного хранилища для картинок catalog."""

    def __init__(
        self,
        endpoint_url: str,
        public_endpoint_url: str,
        access_key: str,
        secret_key: str,
    ) -> None:
        self._endpoint_url = endpoint_url
        self._public_endpoint_url = public_endpoint_url
        self._access_key = access_key
        self._secret_key = secret_key
        self._session = aioboto3.Session()

    @asynccontextmanager
    async def client(
        self, *, endpoint_url: str | None = None
    ) -> AsyncGenerator[Any, None]:
        async with self._session.client(
            "s3",
            endpoint_url=endpoint_url or self._endpoint_url,
            aws_access_key_id=self._access_key,
            aws_secret_access_key=self._secret_key,
        ) as client:
            yield client

    async def read_object(
        self, bucket_name: str, key: str, *, max_bytes: int
    ) -> bytes | None:
        async with self.client() as client:
            try:
                response = await client.get_object(Bucket=bucket_name, Key=key)
            except ClientError as error:
                if error.response.get("Error", {}).get("Code") in {
                    "404",
                    "NoSuchKey",
                    "NotFound",
                }:
                    return None
                raise
            stream = response["Body"]
            async with stream:
                body = bytearray()
                async for chunk in stream.iter_chunks(65_536):
                    if len(body) + len(chunk) > max_bytes:
                        raise ValueError(
                            "Stored product image exceeds the backup size limit"
                        )
                    body.extend(chunk)
            return bytes(body)

    async def put_object(
        self, bucket_name: str, key: str, body: bytes, content_type: str
    ) -> None:
        """Записывает объект безусловно, заменяя уже существующий."""
        async with self.client() as client:
            await client.put_object(
                Bucket=bucket_name,
                Key=key,
                Body=body,
                ContentType=content_type,
            )

    async def delete_object(self, bucket_name: str, key: str) -> None:
        """Удаляет объект, толерантно к его отсутствию."""
        async with self.client() as client:
            try:
                await client.delete_object(Bucket=bucket_name, Key=key)
            except ClientError as error:
                error_code = error.response.get("Error", {}).get("Code", "")
                if error_code not in {"404", "NoSuchKey", "NotFound"}:
                    raise

    async def ensure_bucket_exists(self, bucket_name: str) -> None:
        async with self.client() as client:
            try:
                await client.head_bucket(Bucket=bucket_name)
            except ClientError as error:
                error_code = error.response.get("Error", {}).get("Code", "")
                if error_code not in {"404", "NoSuchBucket", "NotFound"}:
                    raise
                await client.create_bucket(Bucket=bucket_name)

    async def build_presigned_url(
        self, bucket_name: str, key: str, expires_in: int = 3600
    ) -> str:
        """Строит ограниченную по времени ссылку на чтение, не делая bucket
        публичным."""
        async with self.image_url_signer() as signer:
            return await signer.build_presigned_url(bucket_name, key, expires_in)

    @asynccontextmanager
    async def image_url_signer(self) -> AsyncGenerator[S3ImageUrlSigner, None]:
        async with self.client(endpoint_url=self._public_endpoint_url) as client:
            yield S3ImageUrlSigner(client)


class S3ImageUrlSigner:
    def __init__(self, client: Any) -> None:
        self._client = client
        self._signed: OrderedDict[tuple[str, str, int], tuple[float, str]] = (
            OrderedDict()
        )

    async def build_presigned_url(
        self, bucket_name: str, key: str, expires_in: int = 3600
    ) -> str:
        identity = (bucket_name, key, expires_in)
        now = monotonic()
        existing = self._signed.get(identity)
        if existing is not None and now < existing[0]:
            self._signed.move_to_end(identity)
            return existing[1]

        url = self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket_name, "Key": key},
            ExpiresIn=expires_in,
        )
        if inspect.isawaitable(url):
            url = await url
        signed = str(url)
        self._signed[identity] = (now + min(30, expires_in / 10), signed)
        self._signed.move_to_end(identity)
        if len(self._signed) > 1024:
            self._signed.popitem(last=False)
        return signed


def get_storage() -> S3Storage:
    return S3Storage(
        endpoint_url=settings.minio_endpoint,
        public_endpoint_url=settings.minio_public_endpoint,
        access_key=settings.minio_root_user,
        secret_key=settings.minio_root_password,
    )


StorageDI = Annotated[S3Storage, Depends(get_storage)]


async def ensure_minio_bucket() -> None:
    storage = get_storage()
    await storage.ensure_bucket_exists(settings.minio_bucket_name_product)


__all__ = ["S3Storage", "StorageDI", "ensure_minio_bucket", "get_storage"]
