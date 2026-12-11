import asyncio
import json

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from security_identity.identity_client import IdentityClient


async def test_validations_share_the_initial_jwks_refresh() -> None:
    private_key = rsa.generate_private_key(public_exponent=65_537, key_size=2_048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk["kid"] = "test-key"
    token = jwt.encode(
        {"sub": "test-user"},
        private_key,
        algorithm="RS256",
        headers={"kid": jwk["kid"]},
    )
    request_count = 0

    async def jwks(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        await asyncio.sleep(0)
        return httpx.Response(200, json={"keys": [jwk]})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(jwks), base_url="http://test"
    ) as http:
        client = IdentityClient(http)
        claims = await asyncio.gather(*(client.verify_token(token) for _ in range(10)))

    assert request_count == 1
    assert all(result["sub"] == "test-user" for result in claims)


async def test_failed_refresh_is_throttled_while_the_key_cache_is_empty() -> None:
    private_key = rsa.generate_private_key(public_exponent=65_537, key_size=2_048)
    token = jwt.encode({}, private_key, algorithm="RS256", headers={"kid": "test-key"})
    request_count = 0

    async def unavailable(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(503)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(unavailable), base_url="http://test"
    ) as http:
        client = IdentityClient(http)
        with pytest.raises(httpx.HTTPStatusError):
            await client.verify_token(token)
        with pytest.raises(httpx.RequestError, match="temporarily unavailable"):
            await client.verify_token(token)
    assert request_count == 1
