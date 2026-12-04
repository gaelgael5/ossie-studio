"""Une org Salesforce simulée, pour les tests de l'epic Salesforce.

Aucune org réelle n'est jointe : `FakeOrg.handler` se branche sur
`ossie_studio.databases.salesforce.transport` (un `httpx.MockTransport`) et rend ce
que la documentation de Salesforce décrit — point de jeton OAuth (flux *client
credentials*, flux web avec PKCE, jeton de rafraîchissement), liste des versions
d'API, identité de l'utilisateur et de l'org, liste des objets. Les refus reprennent
les codes d'erreur OAuth de Salesforce (`invalid_client_id`, `invalid_client`,
`invalid_grant`…).

Ce que cette org simulée ne prouve pas : le comportement d'une vraie org (voir, dans
chaque ticket, la liste « non vérifié »).
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx

HOST = "acme.my.salesforce.com"
DOMAIN = f"https://{HOST}"
CLIENT_ID = "3MVG9fakeConsumerKey.0123456789abcdefABCDEF"
CLIENT_SECRET = "FAKE-CONSUMER-SECRET-9F8E7D"
ORG_ID = "00D5g000004XyZaEAK"
USER_ID = "0055g00000B1cDeAAJ"
USERNAME = "integration@acme.example"
ORG_NAME = "Acme SAS"

SOBJECTS: list[dict[str, Any]] = [
    {"name": "Account", "label": "Compte", "custom": False, "queryable": True},
    {"name": "Contact", "label": "Contact", "custom": False, "queryable": True},
    {"name": "Facture__c", "label": "Facture", "custom": True, "queryable": True},
    {"name": "AccountHistory", "label": "Historique de compte", "custom": False},
    {"name": "Facture__Share", "label": "Partage de facture", "custom": True},
]


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _oauth_error(error: str, description: str, status: int = 400) -> httpx.Response:
    return httpx.Response(status, json={"error": error, "error_description": description})


@dataclass
class FakeOrg:
    """L'org simulée et ses réglages. Les tests changent ses attributs pour jouer
    une panne, un secret refusé, un jeton révoqué…"""

    host: str = HOST
    client_id: str = CLIENT_ID
    client_secret: str = field(default=CLIENT_SECRET, repr=False)
    org_id: str = ORG_ID
    user_id: str = USER_ID
    username: str = USERNAME
    org_name: str = ORG_NAME
    versions: tuple[str, ...] = ("66.0", "67.0", "68.0")
    # Flux client credentials activé, avec un utilisateur d'exécution désigné.
    client_credentials: bool = True
    # Injoignable (réseau) ; ou une adresse qui répond sans être une org.
    down: bool = False
    not_salesforce: bool = False
    # Salesforce remplace le jeton de rafraîchissement à chaque usage (rotation).
    rotate: bool = False
    # L'API est refusée à l'utilisateur (permission « API Enabled » absente).
    api_disabled: bool = False
    # Les ressources d'identité (noms) sont refusées : il reste les identifiants.
    names_hidden: bool = False
    instance_url: str = ""
    used: int = 120
    limit: int = 15000
    sobjects: list[dict[str, Any]] = field(default_factory=lambda: list(SOBJECTS))
    access_tokens: set[str] = field(default_factory=set)
    refresh_tokens: set[str] = field(default_factory=set)
    codes: dict[str, tuple[str, str]] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)
    grants: list[str] = field(default_factory=list)
    # Tous les jetons remis depuis le début, même révoqués ensuite.
    issued: set[str] = field(default_factory=set)
    # Tout jeton d'accès est refusé, même tout juste remis.
    reject_access: bool = False
    _serial: int = 0

    # --- Ce que fait la personne chez Salesforce ---------------------------------------

    def approve(self, query: dict[str, str]) -> str:
        """La personne s'identifie et accepte : Salesforce rend un code, lié à
        l'adresse de retour et au défi PKCE de la demande."""
        assert query["response_type"] == "code"
        assert query["client_id"] == self.client_id
        assert query["code_challenge_method"] == "S256"
        self._serial += 1
        code = f"aPrx-CODE-{self._serial}"
        self.codes[code] = (query["code_challenge"], query["redirect_uri"])
        return code

    def revoke(self) -> None:
        """L'accès est révoqué côté Salesforce : plus aucun jeton n'est accepté."""
        self.refresh_tokens.clear()
        self.access_tokens.clear()

    def expire_access_tokens(self) -> None:
        self.access_tokens.clear()

    # --- Les réponses de l'org -----------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down or request.url.host != self.host:
            raise httpx.ConnectError("connexion refusée", request=request)
        if self.not_salesforce:
            return httpx.Response(404, text="<html><body>Not Found</body></html>")
        path = request.url.path
        if path == "/services/oauth2/token" and request.method == "POST":
            return self._token(request)
        if path == "/services/data/" and request.method == "GET":
            # La liste des versions se lit sans jeton.
            return httpx.Response(
                200,
                json=[
                    {"label": f"Version {v}", "url": f"/services/data/v{v}", "version": v}
                    for v in self.versions
                ],
            )
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if self.reject_access or token not in self.access_tokens:
            return httpx.Response(
                401,
                json=[{"message": "Session expired or invalid", "errorCode": "INVALID_SESSION_ID"}],
            )
        if request.method != "GET":
            # Cette org simulée refuse toute écriture : le code ne doit en émettre aucune.
            return httpx.Response(405, json=[{"errorCode": "METHOD_NOT_ALLOWED"}])
        return self._api(path)

    def _new_token(self, prefix: str) -> str:
        self._serial += 1
        token = f"{prefix}-{self._serial}-b7c4e1"
        self.issued.add(token)
        return token

    def _granted(self, refresh_token: str = "") -> httpx.Response:
        access = self._new_token("00D5g!AQ-ACCESS")
        self.access_tokens.add(access)
        body: dict[str, Any] = {
            "access_token": access,
            "instance_url": self.instance_url or f"https://{self.host}",
            "id": f"https://login.salesforce.com/id/{self.org_id}/{self.user_id}",
            "token_type": "Bearer",
            "issued_at": "1796300000000",
            "signature": "c2lnbmF0dXJl",
            "scope": "api refresh_token",
        }
        if refresh_token:
            body["refresh_token"] = refresh_token
        return httpx.Response(200, json=body)

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        grant = form.get("grant_type", "")
        self.grants.append(grant)
        if form.get("client_id") != self.client_id:
            return _oauth_error("invalid_client_id", "client identifier invalid")
        if form.get("client_secret") != self.client_secret:
            return _oauth_error("invalid_client", "invalid client credentials")
        if grant == "client_credentials":
            if not self.client_credentials:
                return _oauth_error("invalid_grant", "no client credentials user enabled")
            return self._granted()
        if grant == "refresh_token":
            presented = form.get("refresh_token", "")
            if presented not in self.refresh_tokens:
                return _oauth_error("invalid_grant", "expired access/refresh token")
            if not self.rotate:
                return self._granted()
            self.refresh_tokens.discard(presented)
            renewed = self._new_token("5Aep861-REFRESH")
            self.refresh_tokens.add(renewed)
            return self._granted(renewed)
        if grant == "authorization_code":
            challenge, redirect_uri = self.codes.pop(form.get("code", ""), ("", ""))
            if not challenge:
                return _oauth_error("invalid_grant", "expired authorization code")
            if form.get("redirect_uri") != redirect_uri:
                return _oauth_error(
                    "redirect_uri_mismatch", "redirect_uri must match configuration"
                )
            if _challenge(form.get("code_verifier", "")) != challenge:
                return _oauth_error("invalid_grant", "invalid code verifier")
            refresh = self._new_token("5Aep861-REFRESH")
            self.refresh_tokens.add(refresh)
            return self._granted(refresh)
        return _oauth_error("unsupported_grant_type", "grant type not supported")

    def _api(self, path: str) -> httpx.Response:
        headers = {"Sforce-Limit-Info": f"api-usage={self.used}/{self.limit}"}
        if self.api_disabled:
            return httpx.Response(
                403,
                headers=headers,
                json=[
                    {
                        "message": "The REST API is not enabled for this Organization.",
                        "errorCode": "API_DISABLED_FOR_ORG",
                    }
                ],
            )
        version, _, rest = path.removeprefix("/services/data/v").partition("/")
        if version not in self.versions:
            return httpx.Response(404, headers=headers, json=[{"errorCode": "NOT_FOUND"}])
        if rest == "":
            return httpx.Response(
                200,
                headers=headers,
                json={
                    "sobjects": f"/services/data/v{version}/sobjects",
                    "tooling": f"/services/data/v{version}/tooling",
                    "limits": f"/services/data/v{version}/limits",
                },
            )
        if rest == "chatter/users/me":
            if self.names_hidden:
                return httpx.Response(403, headers=headers, json=[{"errorCode": "FORBIDDEN"}])
            return httpx.Response(
                200,
                headers=headers,
                json={"id": self.user_id, "username": self.username, "displayName": "Intégration"},
            )
        if rest == "connect/organization":
            if self.names_hidden:
                return httpx.Response(403, headers=headers, json=[{"errorCode": "FORBIDDEN"}])
            return httpx.Response(
                200, headers=headers, json={"orgId": self.org_id, "name": self.org_name}
            )
        if rest == "sobjects":
            return httpx.Response(
                200,
                headers=headers,
                json={"encoding": "UTF-8", "maxBatchSize": 200, "sobjects": self.sobjects},
            )
        return httpx.Response(404, headers=headers, json=[{"errorCode": "NOT_FOUND"}])
