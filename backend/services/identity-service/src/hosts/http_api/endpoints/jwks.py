from typing import Annotated

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends

from core.container import Container
from infrastructure.security.keys import (
    build_jwk,
    compute_kid,
    load_private_key,
)


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/.well-known/jwks.json")
    @inject
    def get_jwks(
        key_path: Annotated[
            str, Depends(Provide[Container.config.identity_jwt_private_key_path])
        ],
    ) -> dict[str, list[dict[str, str]]]:
        private_key: RSAPrivateKey = load_private_key(key_path)
        public_key: RSAPublicKey = private_key.public_key()
        kid: str = compute_kid(public_key)
        return {"keys": [build_jwk(public_key, kid)]}

    return router
