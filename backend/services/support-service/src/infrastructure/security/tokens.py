import uuid
from functools import lru_cache

import jwt


@lru_cache(maxsize=16)
def _public_key(value: str, path: str) -> str:
    if value:
        return value
    if path:
        with open(path, encoding="utf-8") as key_file:
            return key_file.read()
    raise RuntimeError(
        "SUPPORT_JWT_PUBLIC_KEY_PATH or SUPPORT_JWT_PUBLIC_KEY is required"
    )


def verified_user_id(
    token: str,
    *,
    require_expiration: bool = False,
    public_key: str,
    public_key_path: str,
    issuer: str,
) -> uuid.UUID:
    payload = jwt.decode(
        token,
        _public_key(public_key, public_key_path),
        algorithms=["RS256"],
        issuer=issuer,
        options={"require": ["exp", "iss", "sub"]} if require_expiration else None,
    )
    return uuid.UUID(str(payload["sub"]))
