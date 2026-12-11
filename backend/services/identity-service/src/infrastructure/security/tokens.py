from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt

from infrastructure.security.keys import compute_kid, load_private_key
from settings import settings

ALGORITHM = "RS256"
ISSUER = "identity-service"


def create_access_token(
    sub: UUID, *, key_path: str | None = None, ttl_hours: int | None = None
) -> str:
    private_key = load_private_key(
        settings.identity_jwt_private_key_path if key_path is None else key_path
    )
    ttl_hours = (
        settings.identity_access_token_ttl_hours if ttl_hours is None else ttl_hours
    )
    kid = compute_kid(private_key.public_key())
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": str(sub),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=ttl_hours)).timestamp()),
        "iss": ISSUER,
    }
    return jwt.encode(payload, private_key, algorithm=ALGORITHM, headers={"kid": kid})


def decode_access_token(token: str, *, key_path: str | None = None) -> dict[str, Any]:
    private_key = load_private_key(
        settings.identity_jwt_private_key_path if key_path is None else key_path
    )
    return jwt.decode(
        token,
        private_key.public_key(),
        algorithms=[ALGORITHM],
        issuer=ISSUER,
    )
