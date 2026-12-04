import uuid
from functools import lru_cache

import jwt

from infrastructure.settings import settings


@lru_cache(maxsize=1)
def _public_key() -> str:
    if settings.support_jwt_public_key:
        return settings.support_jwt_public_key
    if settings.support_jwt_public_key_path:
        with open(settings.support_jwt_public_key_path, encoding="utf-8") as key_file:
            return key_file.read()
    raise RuntimeError(
        "SUPPORT_JWT_PUBLIC_KEY_PATH or SUPPORT_JWT_PUBLIC_KEY is required"
    )


def verified_user_id(token: str, *, require_expiration: bool = False) -> uuid.UUID:
    payload = jwt.decode(
        token,
        _public_key(),
        algorithms=["RS256"],
        issuer=settings.support_jwt_issuer,
        options={"require": ["exp", "iss", "sub"]} if require_expiration else None,
    )
    return uuid.UUID(str(payload["sub"]))
