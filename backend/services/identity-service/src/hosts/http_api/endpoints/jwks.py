from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from fastapi import APIRouter

from infrastructure.security.keys import (
    build_jwk,
    compute_kid,
    load_private_key,
)
from settings import settings

router = APIRouter()


@router.get("/.well-known/jwks.json")
def get_jwks() -> dict[str, list[dict[str, str]]]:
    private_key: RSAPrivateKey = load_private_key(
        settings.identity_jwt_private_key_path
    )
    public_key: RSAPublicKey = private_key.public_key()
    kid: str = compute_kid(public_key)
    return {"keys": [build_jwk(public_key, kid)]}
