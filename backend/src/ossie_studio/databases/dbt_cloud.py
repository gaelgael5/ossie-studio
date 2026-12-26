"""Moteur dbt Cloud (« dbt platform ») : connexion à un compte par **service token**,
lecture de la **structure** seulement (ticket 6bddc167, epic a73adf24).

Une connexion dbt Cloud est une connexion de base comme les autres (même page, même
contrat, mêmes droits) : vérifier, lister, décrire son formulaire. Un seul mode
d'authentification, le jeton de compte (service token) créé par un administrateur dbt,
avec une permission de lecture (« Metadata Only » ou « Read-only ») ; décision de Gael
du 17/12/2026. Le jeton vient de la table des secrets (catégorie `dbt-cloud`) ; il ne
vit qu'en mémoire, dans l'en-tête `Authorization`, le temps d'une opération.

Deux adresses, en clair dans la connexion, telles que dbt les affiche dans Account
settings > Access URLs : celle de l'API d'administration (l'« Access URL » du compte) et
celle de la Discovery API. Les saisir toutes les deux couvre toutes les régions et les
déploiements single tenant.

Garde-fous : seules des adresses `https` d'hôtes de dbt (`*.getdbt.com`, `*.dbt.com`)
sont acceptées ; aucune redirection n'est suivie ; aucun corps de réponse, aucun jeton
n'est journalisé ni recopié dans une erreur (codes stables seulement). Rien n'est écrit
dans le compte dbt : ce module n'émet que des `GET` d'administration et des requêtes
GraphQL de lecture (`POST` de la Discovery API).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog

from ossie_studio.databases.base import (
    CATALOG_QUERY_TIMEOUT_SECONDS,
    CatalogRead,
    DbEngineError,
    DbEngineFormSpec,
    DbFormField,
    DbIdentity,
    DbTable,
)
from ossie_studio.secretstore.destinations import http_destination

log = structlog.get_logger(__name__)

ENGINE = "dbt-cloud"
SECRET_CATEGORY = "dbt-cloud"  # noqa: S105 — nom d'une catégorie

# Adresses du multi-tenant d'Amérique du Nord, proposées par défaut ; un compte d'une
# autre région ou single tenant saisit les siennes.
DEFAULT_ACCESS_URL = "https://cloud.getdbt.com"
DEFAULT_DISCOVERY_URL = "https://metadata.cloud.getdbt.com/graphql"

REQUEST_TIMEOUT = 8.0
# Taille d'une page des listes de l'API d'administration (projets, environnements).
PAGE_SIZE = 100
# Garde-fou : un compte n'a pas des dizaines de milliers de projets ou d'environnements.
MAX_PAGES = 50
_DBT_HOSTS = ("getdbt.com", "dbt.com")
_ACCOUNT_ID = re.compile(r"^[0-9]{1,18}$")
# Environnement de déploiement : les seuls qui ont un état « appliqué » à collecter.
DEPLOYMENT = "deployment"
# Offre sans accès à la Discovery API.
_PLANS_WITHOUT_DISCOVERY = frozenset({"developer"})

# Codes d'erreur propres à dbt Cloud (stables, traduits par l'interface).
URL_INVALID = "dbt_url_invalid"
ACCOUNT_ID_INVALID = "dbt_account_id_invalid"
UNREACHABLE = "dbt_unreachable"
DISCOVERY_UNREACHABLE = "dbt_discovery_unreachable"
ACCOUNT_NOT_FOUND = "dbt_account_not_found"
TOKEN_REFUSED = "dbt_token_refused"  # noqa: S105 — un code d'erreur
TOKEN_FORBIDDEN = "dbt_token_forbidden"  # noqa: S105 — un code d'erreur
DISCOVERY_UNAVAILABLE = "dbt_discovery_unavailable"
QUOTA_EXCEEDED = "dbt_quota_exceeded"
UNEXPECTED = "dbt_unexpected_response"
# Le serveur de dbt a répondu par une erreur : une panne, qui ne dit rien de la requête.
UNAVAILABLE = "dbt_unavailable"
# dbt refuse la requête elle-même : elle demande un champ ou un type qu'il ne connaît pas.
QUERY_REFUSED = "dbt_query_refused"

ERROR_CODES: tuple[str, ...] = (
    URL_INVALID,
    ACCOUNT_ID_INVALID,
    UNREACHABLE,
    DISCOVERY_UNREACHABLE,
    ACCOUNT_NOT_FOUND,
    TOKEN_REFUSED,
    TOKEN_FORBIDDEN,
    DISCOVERY_UNAVAILABLE,
    QUOTA_EXCEEDED,
    UNEXPECTED,
    UNAVAILABLE,
    QUERY_REFUSED,
)

# Point d'injection des tests : un transport httpx qui rend des réponses simulées.
transport: httpx.AsyncBaseTransport | None = None


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, timeout=REQUEST_TIMEOUT, follow_redirects=False)


def normalize_url(value: str, *, keep_path: bool) -> str:
    """Une adresse de dbt, `https://<hôte>` (avec son chemin si `keep_path`). Lève
    DbEngineError(`dbt_url_invalid`) pour un autre schéma, un port, des identifiants
    dans l'adresse ou un hôte hors de dbt."""
    raw = value.strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise DbEngineError(URL_INVALID) from None
    host = (parts.hostname or "").lower().rstrip(".")
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or parts.query
        or parts.fragment
        or not any(host.endswith(f".{suffix}") for suffix in _DBT_HOSTS)
    ):
        raise DbEngineError(URL_INVALID)
    path = parts.path.rstrip("/") if keep_path else ""
    return f"https://{host}{path}"


@dataclass(frozen=True)
class DbtAccess:
    """De quoi appeler dbt Cloud pour un compte : ses adresses normalisées, son
    identifiant, et le jeton (jamais affiché : `repr` le masque)."""

    access_url: str
    discovery_url: str
    account_id: str
    token: str

    def __repr__(self) -> str:
        return f"DbtAccess(account_id={self.account_id!r}, access_url={self.access_url!r})"

    @classmethod
    def from_params(cls, params: Mapping[str, object], token: str) -> DbtAccess:
        account_id = str(params.get("account_id") or "").strip()
        if not _ACCOUNT_ID.fullmatch(account_id):
            raise DbEngineError(ACCOUNT_ID_INVALID)
        return cls(
            access_url=normalize_url(str(params.get("access_url") or ""), keep_path=False),
            discovery_url=normalize_url(str(params.get("discovery_url") or ""), keep_path=True),
            account_id=account_id,
            token=token,
        )

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}


@dataclass(frozen=True)
class DbtEnvironment:
    """Un environnement d'un projet, tel que l'API d'administration le rend."""

    id: str
    name: str
    project_id: str
    project_name: str
    deployment_type: str  # production | staging | "" (général)

    def payload(self) -> dict[str, str]:
        return {
            "id": self.id,
            "name": self.name,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "deployment_type": self.deployment_type,
        }


@dataclass(frozen=True)
class DbtAccount:
    name: str
    plan: str
    environments: tuple[DbtEnvironment, ...]


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _admin_error(status: int) -> str:
    if status == 401:
        return TOKEN_REFUSED
    if status == 403:
        return TOKEN_FORBIDDEN
    if status == 404:
        return ACCOUNT_NOT_FOUND
    if status == 429:
        return QUOTA_EXCEEDED
    return UNEXPECTED


async def _admin_get(
    client: httpx.AsyncClient, access: DbtAccess, path: str, params: dict[str, str] | None = None
) -> Any:
    """Un `GET` de l'API d'administration ; rend le corps JSON ou lève DbEngineError."""
    try:
        response = await client.get(
            f"{access.access_url}{path}", params=params, headers=access.headers()
        )
    except httpx.HTTPError:
        raise DbEngineError(UNREACHABLE) from None
    body = _json(response)
    if response.status_code != 200:
        code = _admin_error(response.status_code)
        log.info("dbt_cloud_admin_refused", status=response.status_code, code=code)
        raise DbEngineError(code)
    if not isinstance(body, dict):
        raise DbEngineError(UNEXPECTED)
    return body


async def _admin_list(
    client: httpx.AsyncClient, access: DbtAccess, resource: str
) -> list[dict[str, Any]]:
    """Toutes les pages d'une liste de l'API d'administration (v3)."""
    found: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        body = await _admin_get(
            client,
            access,
            f"/api/v3/accounts/{access.account_id}/{resource}/",
            {"limit": str(PAGE_SIZE), "offset": str(page * PAGE_SIZE)},
        )
        data = body.get("data")
        if not isinstance(data, list):
            raise DbEngineError(UNEXPECTED)
        found.extend(entry for entry in data if isinstance(entry, dict))
        total = ((body.get("extra") or {}).get("pagination") or {}).get("total_count")
        if len(data) < PAGE_SIZE or (isinstance(total, int) and len(found) >= total):
            break
    return found


_NAME = re.compile(r"\w+")
_INVALID = "GRAPHQL_VALIDATION_FAILED"  # code d'une requête refusée avant exécution
_QUOTES = ("'", '"', "`")


def _extension_code(error: Mapping[str, Any]) -> object:
    extensions = error.get("extensions")
    return extensions.get("code") if isinstance(extensions, dict) else None


def _server_failed(error: Mapping[str, Any]) -> bool:
    """Une erreur du serveur, et non de la requête : née à l'exécution (elle a un `path`,
    selon la norme GraphQL) ou déclarée interne, même si elle cite un champ demandé."""
    code = _extension_code(error)
    return code == "INTERNAL_SERVER_ERROR" or (code != _INVALID and bool(error.get("path")))


def _refuses_query(error: Mapping[str, Any], names: set[str]) -> bool:
    """La requête demande ce que l'API ne connaît pas : l'erreur porte le code de
    validation, ou cite entre guillemets un nom de la requête (« Cannot query field "x" »)."""
    message = str(error.get("message") or "")
    return _extension_code(error) == _INVALID or any(
        f"{quote}{name}{quote}" in message for name in names for quote in _QUOTES
    )


def _graphql_error(errors: list[Any], query: str, status: int) -> str:
    """Le code d'une réponse GraphQL en erreur. Une panne et une requête refusée ne se
    traitent pas de la même façon : seule la seconde fait relire avec moins de champs
    (ticket f044e897). Dans le doute, ce n'est pas un refus : la lecture s'arrête, et ce
    qui était collecté est gardé."""
    entries = [e for e in errors if isinstance(e, dict)]
    lowered = " ".join(str(e.get("message") or "") for e in entries).lower()
    if any(word in lowered for word in ("unauthorized", "not authorized", "forbidden")):
        return DISCOVERY_UNAVAILABLE
    if "rate limit" in lowered or "too many" in lowered:
        return QUOTA_EXCEEDED
    if any(_server_failed(e) for e in entries):
        return UNAVAILABLE
    # Un statut 400 met la requête en cause : certains serveurs GraphQL refusent ainsi.
    names = set(_NAME.findall(query))
    if status == 400 or (entries and all(_refuses_query(e, names) for e in entries)):
        return QUERY_REFUSED
    return UNEXPECTED


async def discovery_query(
    client: httpx.AsyncClient, access: DbtAccess, query: str, variables: dict[str, Any]
) -> dict[str, Any]:
    """Une requête de lecture de la Discovery API ; rend `data`, ou lève DbEngineError.
    Les messages d'erreur GraphQL ne sont jamais recopiés : seulement lus pour trancher."""
    try:
        response = await client.post(
            access.discovery_url,
            json={"query": query, "variables": variables},
            headers={**access.headers(), "Content-Type": "application/json"},
        )
    except httpx.HTTPError:
        raise DbEngineError(DISCOVERY_UNREACHABLE) from None
    body = _json(response)
    status = response.status_code
    errors = body.get("errors") if isinstance(body, dict) else None
    if status in (200, 400) and isinstance(errors, list) and errors:
        code = _graphql_error(errors, query, status)
        log.info("dbt_cloud_discovery_error", status=status, code=code, errors=len(errors))
        raise DbEngineError(code)
    if status != 200:
        refusals = {401: TOKEN_REFUSED, 403: DISCOVERY_UNAVAILABLE, 429: QUOTA_EXCEEDED}
        code = UNAVAILABLE if status >= 500 else refusals.get(status, UNEXPECTED)
        log.info("dbt_cloud_discovery_refused", status=status, code=code)
        raise DbEngineError(code)
    if not isinstance(body, dict):
        raise DbEngineError(UNEXPECTED)
    data = body.get("data")
    if not isinstance(data, dict):
        raise DbEngineError(UNEXPECTED)
    return data


# Sonde de la Discovery API : la plus petite requête qui exige l'accès à un environnement.
_PROBE = "query ($id: BigInt!) { environment(id: $id) { dbtProjectName } }"


def _environments(
    projects: list[dict[str, Any]], environments: list[dict[str, Any]]
) -> tuple[DbtEnvironment, ...]:
    names = {str(p.get("id")): str(p.get("name") or "") for p in projects}
    found = [
        DbtEnvironment(
            id=str(e.get("id")),
            name=str(e.get("name") or ""),
            project_id=str(e.get("project_id") or ""),
            project_name=names.get(str(e.get("project_id")), ""),
            deployment_type=str(e.get("deployment_type") or ""),
        )
        for e in environments
        if str(e.get("type") or "") == DEPLOYMENT and e.get("id") is not None
    ]
    return tuple(sorted(found, key=lambda e: (e.project_name.lower(), e.name.lower(), e.id)))


async def read_account(access: DbtAccess, *, probe_discovery: bool = True) -> DbtAccount:
    """Le compte, ses projets et leurs environnements de déploiement visibles avec ce
    jeton ; puis, si `probe_discovery`, vérifie que la Discovery API répond pour ce
    compte. Lève DbEngineError (code stable)."""
    async with http_client() as client:
        body = await _admin_get(client, access, f"/api/v2/accounts/{access.account_id}/")
        account = body.get("data")
        if not isinstance(account, dict):
            raise DbEngineError(UNEXPECTED)
        plan = str(account.get("plan") or "")
        projects = await _admin_list(client, access, "projects")
        environments = _environments(projects, await _admin_list(client, access, "environments"))
        if probe_discovery:
            if plan.lower() in _PLANS_WITHOUT_DISCOVERY:
                raise DbEngineError(DISCOVERY_UNAVAILABLE)
            if environments:
                await discovery_query(client, access, _PROBE, {"id": int(environments[0].id)})
    return DbtAccount(name=str(account.get("name") or ""), plan=plan, environments=environments)


class DbtCloudEngine:
    """Le moteur, au contrat des bases. dbt Cloud n'a pas de catalogue SQL : la
    structure d'un environnement est lue par l'extracteur (ticket 8871061f)."""

    def secret_destination(self, params: Mapping[str, object]) -> str | None:
        # Le jeton part vers les deux adresses : changer l'une ou l'autre le déplace.
        try:
            access = DbtAccess.from_params(params, "")
        except DbEngineError:
            return None
        admin = http_destination(access.access_url)
        discovery = http_destination(access.discovery_url)
        return f"{admin} {discovery}" if admin and discovery else None

    async def verify(self, params: dict[str, str], secret_value: str) -> DbIdentity:
        access = DbtAccess.from_params(params, secret_value)
        account = await read_account(access)
        # Ce que la connexion garde en clair : les adresses normalisées et ce que la
        # vérification a appris du compte. Jamais le jeton.
        details = {
            "account_id": access.account_id,
            "access_url": access.access_url,
            "discovery_url": access.discovery_url,
            "account_name": account.name,
            "plan": account.plan,
            "environments": str(len(account.environments)),
        }
        return DbIdentity(f"{account.name} ({access.account_id})", account.plan, details)

    async def list_environments(
        self, params: Mapping[str, object], secret_value: str
    ) -> list[DbtEnvironment]:
        """Les environnements de déploiement visibles, pour qu'une source en choisisse un."""
        access = DbtAccess.from_params(params, secret_value)
        return list((await read_account(access, probe_discovery=False)).environments)

    async def list_structure(self, params: dict[str, str], secret_value: str) -> list[DbTable]:
        # Le « schéma » d'un compte dbt est le projet ; ses « tables », ses environnements.
        return [
            DbTable(schema=e.project_name or e.project_id, name=e.name)
            for e in await self.list_environments(params, secret_value)
        ]

    async def read_catalog(
        self,
        params: dict[str, str],
        secret_value: str,
        *,
        schemas: list[str] | None,
        exclusions: list[str] | None,
        query_timeout: float = CATALOG_QUERY_TIMEOUT_SECONDS,
    ) -> CatalogRead:
        return CatalogRead()

    def form_spec(self) -> DbEngineFormSpec:
        return DbEngineFormSpec(
            engine=ENGINE,
            secret_category=SECRET_CATEGORY,
            secret_kind="masked",  # noqa: S106 — forme de saisie, pas un secret
            target_field="access_url",
            fields=(
                DbFormField("account_id", "text"),
                DbFormField("access_url", "text", default=DEFAULT_ACCESS_URL),
                DbFormField("discovery_url", "text", default=DEFAULT_DISCOVERY_URL),
            ),
        )
