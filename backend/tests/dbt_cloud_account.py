"""Un compte dbt Cloud simulé, pour les tests (aucun compte réel en CI).

Répond comme l'API d'administration (v2 pour le compte, v3 paginée pour les projets et
les environnements) et comme la Discovery API (GraphQL). Données inventées.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

ACCOUNT_ID = "70403"
ACCOUNT_NAME = "Acme Analytics"
ACCESS_URL = "https://acme1.us1.dbt.com"
DISCOVERY_URL = "https://acme1.metadata.us1.dbt.com/graphql"
TOKEN = "dbtc_service_token_de_test_7f3a9c"
ENVIRONMENT_ID = "102"

_CONNECTION = re.compile(r"\b(applied|definition) \{ (\w+)\(first")


def _selected(query: str) -> dict[str, Any]:
    """Les champs demandés par une requête, en arbre (arguments retirés)."""
    root: dict[str, Any] = {}
    stack, last = [root], ""
    for token in re.findall(r"\w+|[{}]", re.sub(r"\([^()]*\)", "", query)):
        if token == "{":
            stack.append(stack[-1][last])
        elif token == "}":
            stack.pop()
        else:
            last = token
            stack[-1].setdefault(last, {})
    return root["query"]


def _paths(tree: dict[str, Any], prefix: str = "") -> set[str]:
    found: set[str] = set()
    for name, sub in tree.items():
        found |= {prefix + name} | _paths(sub, f"{prefix}{name}.")
    return found


def _project(value: Any, tree: dict[str, Any]) -> Any:
    """Ce que GraphQL rend d'une valeur : les champs demandés, et eux seuls."""
    if isinstance(value, list):
        return [_project(v, tree) for v in value]
    if not tree or not isinstance(value, dict):
        return value
    return {name: _project(value.get(name), sub) for name, sub in tree.items()}


@dataclass
class Outage:
    """Une panne de dbt : les `times` prochaines requêtes qui demandent `field` reçoivent
    `status` et `body` (du HTML par défaut) ; à partir de la deuxième page si `next_page`."""

    field: str
    status: int = 502
    times: int = 1
    body: Any = "<html>Bad Gateway</html>"
    next_page: bool = False


def _columns(*names: str, lineage: dict[str, list[dict[str, str]]] | None = None) -> dict[str, Any]:
    return {
        "owner": "transform",
        "columns": [
            {
                "name": n,
                "type": "TEXT" if n != "id" else "NUMBER",
                "description": f"Colonne {n}",
                "tags": ["pii"] if n == "email" else [],
                "lineage": (lineage or {}).get(n, []),
            }
            for n in names
        ],
    }


def sample_nodes() -> dict[str, list[dict[str, Any]]]:
    """Un environnement de librairie en ligne : au moins un nœud de chaque type."""
    return {
        "models": [
            {
                "uniqueId": "model.librairie.commandes",
                "name": "commandes",
                "description": "Une ligne par commande.",
                "resourceType": "model",
                "filePath": "models/marts/commandes.sql",
                "tags": ["marts", "finance"],
                "meta": {"owner": "equipe-ventes", "niveau": 2},
                "fqn": ["librairie", "marts", "commandes"],
                "database": "ANALYTICS",
                "schema": "MARTS",
                "alias": "FCT_COMMANDES",
                "materializedType": "table",
                "access": "public",
                "config": {"materialized": "table", "group": "ventes"},
                "catalog": _columns(
                    "id",
                    "client_id",
                    "email",
                    lineage={
                        "client_id": [
                            {"uniqueId": "source.librairie.boutique.clients", "name": "id"}
                        ]
                    },
                ),
                "parents": [
                    {"uniqueId": "source.librairie.boutique.clients"},
                    {"uniqueId": "seed.librairie.pays"},
                ],
                "children": [{"uniqueId": "exposure.librairie.tableau_ventes"}],
            }
        ],
        "sources": [
            {
                "uniqueId": "source.librairie.boutique.clients",
                "name": "clients",
                "description": "Les clients de la boutique.",
                "resourceType": "source",
                "filePath": "models/staging/sources.yml",
                "tags": [],
                "meta": {},
                "database": "RAW",
                "schema": "BOUTIQUE",
                "identifier": "CLIENTS",
                "sourceName": "boutique",
                "catalog": _columns("id", "email"),
                "children": [{"uniqueId": "model.librairie.commandes"}],
            }
        ],
        "seeds": [
            {
                "uniqueId": "seed.librairie.pays",
                "name": "pays",
                "description": "",
                "resourceType": "seed",
                "filePath": "seeds/pays.csv",
                "tags": [],
                "database": "ANALYTICS",
                "schema": "SEEDS",
                "alias": "PAYS",
                # `dbt docs generate` jamais lancé pour ce seed : pas de catalogue.
                "catalog": None,
                "children": [{"uniqueId": "model.librairie.commandes"}],
            }
        ],
        "snapshots": [
            {
                "uniqueId": "snapshot.librairie.clients_historique",
                "name": "clients_historique",
                "resourceType": "snapshot",
                "filePath": "snapshots/clients.sql",
                "tags": [],
                "database": "ANALYTICS",
                "schema": "SNAPSHOTS",
                "alias": "CLIENTS_HISTORIQUE",
                "catalog": _columns("id", "dbt_valid_from"),
                "parents": [{"uniqueId": "source.librairie.boutique.clients"}],
            }
        ],
        "tests": [
            {
                "uniqueId": "test.librairie.not_null_commandes_id.5a1b",
                "name": "not_null_commandes_id",
                "resourceType": "test",
                "filePath": "models/marts/schema.yml",
                "tags": [],
                "testType": "GENERIC_DATA_TEST",
                "columnName": "id",
                "parents": [{"uniqueId": "model.librairie.commandes"}],
            }
        ],
        "exposures": [
            {
                "uniqueId": "exposure.librairie.tableau_ventes",
                "name": "tableau_ventes",
                "description": "Le tableau de bord des ventes.",
                "resourceType": "exposure",
                "filePath": "models/exposures.yml",
                "tags": [],
                "exposureType": "dashboard",
                "url": "https://bi.example.com/ventes",
                "ownerName": "Équipe ventes",
                "parents": [{"uniqueId": "model.librairie.commandes"}],
            }
        ],
        "metrics": [
            {
                "uniqueId": "metric.librairie.chiffre_affaires",
                "name": "chiffre_affaires",
                "description": "Somme des montants.",
                "resourceType": "metric",
                "filePath": "models/metrics.yml",
                "tags": [],
                "type": "simple",
                "parents": [{"uniqueId": "semantic_model.librairie.commandes"}],
            }
        ],
        "semanticModels": [
            {
                "uniqueId": "semantic_model.librairie.commandes",
                "name": "commandes",
                "resourceType": "semantic_model",
                "filePath": "models/semantic.yml",
                "tags": [],
                "parents": [{"uniqueId": "model.librairie.commandes"}],
            }
        ],
        "macros": [
            {
                "uniqueId": "macro.librairie.centimes_en_euros",
                "name": "centimes_en_euros",
                "resourceType": "macro",
                "filePath": "macros/montants.sql",
                "tags": [],
            }
        ],
    }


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
    # Discovery API : les nœuds de l'environnement `ENVIRONMENT_ID`, par champ GraphQL.
    nodes: dict[str, list[dict[str, Any]]] = field(default_factory=sample_nodes)
    # Champs (de nœud ou de connexion) que l'API ne connaît pas, par leur nom ou la fin de
    # leur chemin (`columns.tags`) : une requête qui en demande un est refusée par une
    # erreur GraphQL, avec le statut `refusal_status` (200 ou 400 selon les serveurs).
    unknown_fields: set[str] = field(default_factory=set)
    refusal_status: int = 200
    outage: Outage | None = None
    # `applied` vaut null : aucun run réussi.
    applied_null: bool = False
    page_size_cap: int | None = None
    # `totalCount` annoncé plus grand que la réalité (nœuds perdus).
    total_bonus: int = 0
    # Après tant d'appels à la Discovery API : `cut_status` (429…), ou coupure si None.
    cut_after: int | None = None
    cut_status: int | None = None
    discovery_calls: int = 0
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
        self.discovery_calls += 1
        if self.cut_after is not None and self.discovery_calls > self.cut_after:
            if self.cut_status is None:
                raise httpx.ReadError("coupure", request=request)
            return httpx.Response(self.cut_status)
        body = json.loads(request.content)
        query = str(body.get("query", ""))
        variables = body.get("variables") or {}
        tree = _selected(query)
        paths = _paths(tree)

        def asks(name: str) -> bool:
            return any(p == name or p.endswith(f".{name}") for p in paths)

        outage = self.outage
        if (
            outage is not None
            and outage.times > 0
            and asks(outage.field)
            and (variables.get("after") or not outage.next_page)
        ):
            outage.times -= 1
            if isinstance(outage.body, str):
                return httpx.Response(outage.status, text=outage.body)
            return httpx.Response(outage.status, json=outage.body)
        unknown = [f for f in sorted(self.unknown_fields) if asks(f)]
        if unknown:
            message = f"Cannot query field '{unknown[0].split('.')[-1]}'"
            return httpx.Response(
                self.refusal_status, json={"data": None, "errors": [{"message": message}]}
            )
        if str(variables.get("id")) != ENVIRONMENT_ID:
            return httpx.Response(200, json={"data": {"environment": None}})
        found = _CONNECTION.search(query)
        if found is None:
            return httpx.Response(
                200, json={"data": {"environment": {"dbtProjectName": "entrepot"}}}
            )
        state, name = found.groups()
        if state == "applied" and self.applied_null:
            return httpx.Response(200, json={"data": {"environment": {state: None}}})
        rows = self.nodes.get(name, [])
        first = int(variables.get("first") or 100)
        if self.page_size_cap is not None:
            first = min(first, self.page_size_cap)
        offset = int(variables.get("after") or 0)
        page = rows[offset : offset + first]
        end = offset + len(page)
        wanted = tree["environment"][state][name]["edges"]["node"]
        connection = {
            "edges": [{"node": _project(n, wanted)} for n in page],
            "pageInfo": {"hasNextPage": end < len(rows), "endCursor": str(end)},
            "totalCount": len(rows) + self.total_bonus,
        }
        return httpx.Response(200, json={"data": {"environment": {state: {name: connection}}}})
