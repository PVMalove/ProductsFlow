from collections.abc import Sequence
from uuid import UUID

from kernel_platform.security.keycloak_access import (
    InvalidAccessToken,
    KeycloakAccessVerifier,
    KeycloakExchange,
    KeycloakUnavailable,
)

from core.application.ports import CatalogQuotePort, QuoteLine


class DelegatingCatalogClient:
    def __init__(
        self,
        catalog: CatalogQuotePort,
        verifier: KeycloakAccessVerifier,
        exchange: KeycloakExchange,
    ) -> None:
        self._catalog = catalog
        self._verifier = verifier
        self._exchange = exchange

    async def get_quotes(
        self, items: Sequence[tuple[UUID, int]], *, bearer_token: str
    ) -> list[QuoteLine] | None:
        try:
            subject = await self._verifier.verify(bearer_token)
            delegated = await self._exchange.exchange(bearer_token, subject)
        except InvalidAccessToken, KeycloakUnavailable:
            return None
        return await self._catalog.get_quotes(items, bearer_token=delegated)
