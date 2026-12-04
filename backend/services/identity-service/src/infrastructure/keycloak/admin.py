import re
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx

_SESSION = re.compile(r"[A-Za-z0-9_-]{1,256}")


class KeycloakSyncError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class KeycloakAdmin:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        issuer: str,
        client: str,
        secret: str,
        production: bool,
    ) -> None:
        parts = urlsplit(issuer)
        prefix, separator, realm = parts.path.rpartition("/realms/")
        schemes = {"https"} if production else {"http", "https"}
        if (
            parts.scheme not in schemes
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
            or not separator
            or "/" in realm
            or not realm
            or not client
            or not secret
        ):
            raise ValueError("Keycloak Admin requires a trusted issuer and credentials")
        self._http = http
        self.issuer = issuer
        authority = f"{parts.scheme}://{parts.netloc}"
        self._admin = f"{authority}{prefix}/admin/realms/{quote(realm, safe='')}"
        self._auth = (client, secret)

    async def reconcile(
        self, *, issuer: str, subject: UUID, user_id: UUID, enabled: bool, revoke: bool
    ) -> None:
        if issuer != self.issuer:
            raise KeycloakSyncError("issuer_mismatch")
        user = f"{self._admin}/users/{subject}"
        try:
            token = await self._http.post(
                self.issuer + "/protocol/openid-connect/token",
                data={"grant_type": "client_credentials", "scope": "kc-admin-api"},
                auth=self._auth,
            )
            token.raise_for_status()
            authorization = {"Authorization": "Bearer " + token.json()["access_token"]}
            response = await self._request("GET", user, authorization)
            profile = response.json()
            if (
                profile.get("id") != str(subject)
                or profile.get("attributes", {}).get("pf_user_id") != [str(user_id)]
                or not isinstance(profile.get("enabled"), bool)
            ):
                raise KeycloakSyncError("binding_mismatch")
            current = profile["enabled"]
            if revoke:
                if current:
                    await self._request(
                        "PUT", user, authorization, json={"enabled": False}
                    )
                await self._request("POST", user + "/logout", authorization)
                await self._revoke_offline(user, subject, authorization)
                current = False
            if current != enabled:
                await self._request(
                    "PUT", user, authorization, json={"enabled": enabled}
                )
        except httpx.HTTPStatusError as error:
            code = {
                401: "admin_access_denied",
                403: "admin_access_denied",
                404: "keycloak_user_not_found",
            }.get(error.response.status_code, "keycloak_unavailable")
            raise KeycloakSyncError(code) from None
        except httpx.HTTPError:
            raise KeycloakSyncError("keycloak_unavailable") from None
        except ValueError, TypeError, KeyError, AttributeError:
            raise KeycloakSyncError("invalid_keycloak_response") from None

    async def _request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        *,
        json: dict[str, bool] | None = None,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        response = await self._http.request(
            method, url, headers=headers, json=json, params=params
        )
        response.raise_for_status()
        return response

    async def _revoke_offline(
        self, user: str, subject: UUID, headers: dict[str, str]
    ) -> None:
        consents = (await self._request("GET", user + "/consents", headers)).json()
        if not isinstance(consents, list):
            raise ValueError("invalid consents")
        clients = {
            UUID(grant["client"])
            for item in consents
            for grant in item["additionalGrants"]
            if grant["key"] == "Offline Token"
        }
        removed: set[str] = set()
        for client in clients:
            sessions = (
                await self._request("GET", f"{user}/offline-sessions/{client}", headers)
            ).json()
            if not isinstance(sessions, list):
                raise ValueError("invalid offline sessions")
            for session in sessions:
                session_id = session["id"]
                if session["userId"] != str(subject) or not _SESSION.fullmatch(
                    session_id
                ):
                    raise KeycloakSyncError("offline_session_mismatch")
                if session_id in removed:
                    continue
                try:
                    await self._request(
                        "DELETE",
                        f"{self._admin}/sessions/{session_id}",
                        headers,
                        params={"isOffline": "true"},
                    )
                except httpx.HTTPStatusError as error:
                    if error.response.status_code != 404:
                        raise
                removed.add(session_id)
