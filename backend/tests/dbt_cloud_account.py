"""Un compte dbt Cloud simulé, pour les tests (aucun compte réel en CI).

Répond comme l'API d'administration (v2 pour le compte, v3 paginée pour les projets et
les environnements) et comme la Discovery API (GraphQL). Données inventées.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

ACCOUNT_ID = "70403"
ACCOUNT_NAME = "Acme Analytics"
ACCESS_URL = "https://acme1.us1.dbt.com"
DISCOVERY_URL = "https://acme1.metadata.us1.dbt.com/graphql"
TOKEN = "dbtc_service_token_de_test_7f3a9c"


@dataclass
class FakeDbtAccount:
    """`status` : réponse forcée de l'API d'administration ; `discovery_status` : de la
    Discovery API ; `unreachable` : les hôtes qui ne répondent pas."""

    plan: str = "enterprise"
    valid_tokens: set[str] = field(default_factory=lambda: {TOKEN})
    status: int | None = None
    discovery_status: int | None = None
    discovery_errors: list[dict[str, Any]] | None = None
    unreachable: set[str] = field(default_factory=set)
    projects: list[dict[str, Any]] = field(
        default_factory=lambda: [{"id": 11, "name": "Entrepôt"}, {"id": 12, "name": "Finance"}]
    )
    environments: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"id": 101, "name": "Développement", "project_id": 11, "type": "development"},
            {
                "id": 102,
                "name": "Production",
                "project_id": 11,
                "type": "deployment",
                "deployment_type": "production",
            },
            {
                "id": 201,
                "name": "Recette",
                "project_id": 12,
                "type": "deployment",
                "deployment_type": "staging",
            },
        ]
    )
    requests: list[httpx.Request] = field(default_factory=list)
    # Ce que chaque appel a envoyé dans `Authorization` (pour vérifier le jeton utilisé).
    authorizations: list[str] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host in self.unreachable:
            raise httpx.ConnectError("injoignable", request=request)
        auth = request.headers.get("authorization", "")
        self.authorizations.append(auth)
        token = auth.removeprefix("Bearer ")
        if f"https://{request.url.host}" == ACCESS_URL:
            return self._admin(request, token)
        if str(request.url) == DISCOVERY_URL:
            return self._discovery(request, token)
        return httpx.Response(404)

    def _admin(self, request: httpx.Request, token: str) -> httpx.Response:
        if request.method != "GET":
            return httpx.Response(405)
        if token not in self.valid_tokens:
            return httpx.Response(401, json={"status": {"is_success": False}})
        if self.status is not None:
            return httpx.Response(self.status, json={"status": {"is_success": False}})
        path = request.url.path
        if path == f"/api/v2/accounts/{ACCOUNT_ID}/":
            return httpx.Response(
                200, json={"data": {"id": int(ACCOUNT_ID), "name": ACCOUNT_NAME, "plan": self.plan}}
            )
        prefix = f"/api/v3/accounts/{ACCOUNT_ID}/"
        if path in (f"{prefix}projects/", f"{prefix}environments/"):
            rows = self.projects if path.endswith("projects/") else self.environments
            limit = int(request.url.params.get("limit", "100"))
            offset = int(request.url.params.get("offset", "0"))
            page = rows[offset : offset + limit]
            return httpx.Response(
                200,
                json={
                    "data": page,
                    "extra": {"pagination": {"count": len(page), "total_count": len(rows)}},
                },
            )
        return httpx.Response(404, json={"status": {"is_success": False}})

    def _discovery(self, request: httpx.Request, token: str) -> httpx.Response:
        if request.method != "POST":
            return httpx.Response(405)
        if token not in self.valid_tokens:
            return httpx.Response(401)
        if self.discovery_status is not None:
            return httpx.Response(self.discovery_status)
        if self.discovery_errors is not None:
            return httpx.Response(200, json={"data": None, "errors": self.discovery_errors})
        body = json.loads(request.content)
        return httpx.Response(
            200, json={"data": {"environment": {"dbtProjectName": "entrepot"}}, "_q": body}
        )
