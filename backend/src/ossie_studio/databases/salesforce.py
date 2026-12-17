"""Moteur Salesforce : connexion à une org par OAuth, lecture de la **structure**
seulement (ticket 8f6ce237).

Deux modes, les seuls permis :

- **compte technique** (`client_credentials`) : flux OAuth *client credentials* ;
  l'org a désigné un utilisateur d'intégration, au nom de qui les appels sont faits ;
- **connexion utilisateur** (`user`) : flux OAuth web avec PKCE ; l'application garde
  un jeton de rafraîchissement (table des secrets) et s'en sert pour obtenir, à chaque
  usage, un jeton d'accès. Les appels sont faits avec les droits de cette personne.

Jamais de flux *username-password*, jamais d'autre portée que `api` et
`refresh_token`. Le jeton d'accès ne vit qu'en mémoire, le temps d'une opération ;
le secret client et le jeton de rafraîchissement viennent de la table des secrets.
Rien n'est écrit dans l'org : ce module n'émet que des `GET` de métadonnées (et le
`POST` du point de jeton OAuth). La collecte (`sources/salesforce_org.py`) y ajoute le
`POST` de la ressource *composite*, qui ne fait que grouper des `GET`.

Garde-fous : seule une adresse **My Domain** (`https://<domaine>.my.salesforce.com`)
est acceptée ; l'adresse d'instance rendue par Salesforce doit être une adresse
Salesforce ; aucune redirection n'est suivie ; aucun corps de réponse, aucun jeton
n'est journalisé ni recopié dans une erreur (codes stables seulement).
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlencode, urlsplit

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
from ossie_studio.parsers.salesforce_format import classify_family
from ossie_studio.secretstore.targets import http_target

log = structlog.get_logger(__name__)

ENGINE = "salesforce"
MODE_CLIENT = "client_credentials"
MODE_USER = "user"
MODES: tuple[str, ...] = (MODE_CLIENT, MODE_USER)

# Catégories de secrets : le secret client de l'External Client App, saisi par
# l'administrateur ; le jeton de rafraîchissement, rangé par le serveur.
SECRET_CATEGORY = "salesforce"  # noqa: S105 — nom d'une catégorie
TOKEN_CATEGORY = "salesforce-token"  # noqa: S105 — nom d'une catégorie

# Portées demandées, et aucune autre.
SCOPES: tuple[str, ...] = ("api", "refresh_token")

# Version d'API retenue par défaut (Winter '27), inscrite dans la connexion. Si
# l'org ne la propose pas, la plus récente qu'elle propose est prise à la place.
DEFAULT_API_VERSION = "68.0"

REQUEST_TIMEOUT = 8.0
_DOMAIN_SUFFIXES = (".my.salesforce.com", ".my.salesforce.mil")
_INSTANCE_SUFFIXES = (".salesforce.com", ".salesforce.mil")
_CLIENT_ID = re.compile(r"^[\x21-\x7e]{1,300}$")
_ID_URL = re.compile(r"/id/([A-Za-z0-9]{15,18})/([A-Za-z0-9]{15,18})/?$")
_VERSION = re.compile(r"^\d{1,3}\.\d$")
_LIMIT_INFO = re.compile(r"api-usage=(\d+)/(\d+)")

GRANT_CLIENT = "client_credentials"
GRANT_REFRESH = "refresh_token"
GRANT_CODE = "authorization_code"

# Codes d'erreur propres à Salesforce (stables, traduits par l'interface).
DOMAIN_INVALID = "sf_domain_invalid"
DOMAIN_UNREACHABLE = "sf_domain_unreachable"
CLIENT_UNKNOWN = "sf_client_unknown"
SECRET_REJECTED = "sf_secret_rejected"  # noqa: S105 — un code d'erreur
FLOW_DISABLED = "sf_flow_disabled"
TOKEN_REVOKED = "sf_token_revoked"  # noqa: S105 — un code d'erreur
API_DISABLED = "sf_api_disabled"
QUOTA_EXHAUSTED = "sf_quota_exhausted"
OAUTH_FAILED = "sf_oauth_failed"
SESSION_REFUSED = "sf_session_refused"
UNEXPECTED = "sf_unexpected_response"
MODE_INVALID = "sf_mode_invalid"
CLIENT_ID_INVALID = "sf_client_id_invalid"
USER_FLOW_REQUIRED = "sf_user_flow_required"

# Point d'injection des tests : un transport httpx qui rend des réponses simulées.
transport: httpx.AsyncBaseTransport | None = None


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, timeout=REQUEST_TIMEOUT, follow_redirects=False)


def normalize_domain(value: str) -> str:
    """L'adresse My Domain d'une org, sous la forme `https://<hôte>`. Lève
    DbEngineError(`sf_domain_invalid`) si ce n'en est pas une (autre schéma, port,
    identifiants dans l'adresse, hôte hors `*.my.salesforce.com`)."""
    raw = value.strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise DbEngineError(DOMAIN_INVALID) from None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or not any(host.endswith(suffix) and host != suffix[1:] for suffix in _DOMAIN_SUFFIXES)
    ):
        raise DbEngineError(DOMAIN_INVALID)
    return f"https://{host}"


def domain_target(domain: str) -> str | None:
    """Où part le secret client (et le jeton de rafraîchissement) d'une connexion à ce
    domaine (faille H4, `secretstore/targets.py`) : l'origine de l'org. Un autre domaine
    Salesforce est une autre org, peut-être celle d'un autre. None pour un domaine
    invalide : un secret partagé n'y part pas."""
    try:
        return http_target(normalize_domain(domain))
    except DbEngineError:
        return None


def _instance_url(value: object, domain: str) -> str:
    """L'adresse d'instance rendue avec un jeton : c'est là que partent les appels
    d'API, avec le jeton. Elle doit être une adresse Salesforce en HTTPS."""
    if not isinstance(value, str) or not value:
        return domain
    parts = urlsplit(value)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not any(host.endswith(s) for s in _INSTANCE_SUFFIXES):
        raise DbEngineError(UNEXPECTED)
    return f"https://{host}"


@dataclass(frozen=True)
class SfAccess:
    """De quoi s'identifier auprès d'une org. Les secrets ne s'affichent jamais."""

    domain: str
    client_id: str
    mode: str
    client_secret: str = field(repr=False, default="")
    refresh_token: str = field(repr=False, default="")
    api_version: str = ""

    @classmethod
    def from_params(
        cls, params: Mapping[str, str], *, client_secret: str, refresh_token: str = ""
    ) -> SfAccess:
        """Depuis les paramètres en clair d'une connexion. Lève DbEngineError."""
        mode = str(params.get("mode") or MODE_CLIENT)
        if mode not in MODES:
            raise DbEngineError(MODE_INVALID)
        client_id = str(params.get("client_id") or "").strip()
        if not _CLIENT_ID.fullmatch(client_id):
            raise DbEngineError(CLIENT_ID_INVALID)
        version = str(params.get("api_version") or "")
        return cls(
            domain=normalize_domain(str(params.get("domain") or "")),
            client_id=client_id,
            mode=mode,
            client_secret=client_secret,
            refresh_token=refresh_token,
            api_version=version if _VERSION.fullmatch(version) else "",
        )


@dataclass(frozen=True)
class SfToken:
    """Un jeton d'accès et ce que Salesforce dit avec : instance, org, utilisateur."""

    access_token: str = field(repr=False)
    instance_url: str
    org_id: str
    user_id: str
    refresh_token: str = field(repr=False, default="")


@dataclass(frozen=True)
class SfIdentity:
    """Ce qu'une vérification apprend : qui est connecté, à quelle org, par quelle
    version d'API."""

    username: str
    user_id: str
    org_id: str
    org_name: str
    api_version: str

    def as_db_identity(self) -> DbIdentity:
        return DbIdentity(
            username=self.username or self.user_id,
            server_version=f"API v{self.api_version}",
            details={
                "api_version": self.api_version,
                "org_id": self.org_id,
                "org_name": self.org_name,
                "user_id": self.user_id,
            },
        )


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def oauth_error_code(body: Any, grant: str) -> str:
    """Le refus du point de jeton, ramené à une cause que l'écran sait dire. Le
    texte de Salesforce n'est jamais recopié : seulement lu pour trancher."""
    if not isinstance(body, dict) or not body.get("error"):
        # Pas une réponse OAuth : il n'y a pas d'org Salesforce à cette adresse.
        return DOMAIN_UNREACHABLE
    error = str(body.get("error")).lower()
    description = str(body.get("error_description") or "").lower()
    if error == "invalid_client_id":
        return CLIENT_UNKNOWN
    if error == "invalid_client":
        return CLIENT_UNKNOWN if "identifier" in description else SECRET_REJECTED
    if "not supported on this domain" in description:
        return DOMAIN_INVALID
    if grant == GRANT_REFRESH and error in ("invalid_grant", "inactive_user", "inactive_org"):
        return TOKEN_REVOKED
    if grant == GRANT_CLIENT and error in (
        "invalid_grant",
        "unsupported_grant_type",
        "unauthorized_client",
        "invalid_request",
        "inactive_user",
    ):
        return FLOW_DISABLED
    return OAUTH_FAILED


def _token_from(body: Any, domain: str) -> SfToken:
    if not isinstance(body, dict) or not isinstance(body.get("access_token"), str):
        raise DbEngineError(UNEXPECTED)
    match = _ID_URL.search(str(body.get("id") or ""))
    refresh = body.get("refresh_token")
    return SfToken(
        access_token=body["access_token"],
        instance_url=_instance_url(body.get("instance_url"), domain),
        org_id=match.group(1) if match else "",
        user_id=match.group(2) if match else "",
        refresh_token=refresh if isinstance(refresh, str) else "",
    )


async def request_token(
    client: httpx.AsyncClient, domain: str, form: dict[str, str], grant: str
) -> SfToken:
    """Demande un jeton au point de jeton de l'org. Lève DbEngineError (code stable)."""
    try:
        response = await client.post(
            f"{domain}/services/oauth2/token",
            data={"grant_type": grant, **form},
            headers={"Accept": "application/json"},
        )
    except httpx.HTTPError:
        raise DbEngineError(DOMAIN_UNREACHABLE) from None
    body = _json(response)
    if response.status_code != 200:
        code = oauth_error_code(body, grant)
        log.info("salesforce_token_refused", grant=grant, status=response.status_code, code=code)
        raise DbEngineError(code)
    return _token_from(body, domain)


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorize_url(domain: str, client_id: str, redirect_uri: str, state: str, verifier: str) -> str:
    """Adresse où envoyer le navigateur : flux web avec PKCE (S256), portées `api`
    et `refresh_token` seulement."""
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "scope": " ".join(SCOPES),
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    return f"{domain}/services/oauth2/authorize?{urlencode(query)}"


async def exchange_code(
    access: SfAccess, *, code: str, redirect_uri: str, verifier: str
) -> SfToken:
    """Échange le code d'autorisation contre les jetons (flux web, PKCE)."""
    async with http_client() as client:
        return await request_token(
            client,
            access.domain,
            {
                "code": code,
                "client_id": access.client_id,
                "client_secret": access.client_secret,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
            GRANT_CODE,
        )


Rotated = Callable[[str], Awaitable[None]]


class SalesforceSession:
    """Une suite d'appels à une org pour une connexion. Obtient le jeton d'accès au
    premier appel ; s'il est refusé en cours de route (échu), en redemande un **une
    fois** puis rejoue l'appel. Compte les appels d'API et retient le quota lu dans
    les réponses (`Sforce-Limit-Info`).

    `on_rotated` : appelé avec le nouveau jeton de rafraîchissement quand Salesforce
    en rend un autre (rotation), pour qu'il soit rangé dans la table des secrets."""

    def __init__(
        self,
        access: SfAccess,
        *,
        on_rotated: Rotated | None = None,
        token: SfToken | None = None,
    ) -> None:
        self.access = access
        self.version = access.api_version or DEFAULT_API_VERSION
        self.calls = 0
        self.usage: tuple[int, int] | None = None
        self._on_rotated = on_rotated
        self._refresh_token = access.refresh_token
        self._token = token
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> Self:
        self._client = http_client()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            msg = "SalesforceSession s'utilise dans un bloc `async with`"
            raise RuntimeError(msg)
        return self._client

    async def login(self) -> SfToken:
        """Obtient un jeton d'accès selon le mode de la connexion."""
        access = self.access
        form = {"client_id": access.client_id, "client_secret": access.client_secret}
        if access.mode == MODE_USER:
            if not self._refresh_token:
                raise DbEngineError(TOKEN_REVOKED)
            form["refresh_token"] = self._refresh_token
            grant = GRANT_REFRESH
        else:
            grant = GRANT_CLIENT
        token = await request_token(self._http(), access.domain, form, grant)
        if token.refresh_token and token.refresh_token != self._refresh_token:
            self._refresh_token = token.refresh_token
            if self._on_rotated is not None:
                await self._on_rotated(token.refresh_token)
        self._token = token
        return token

    def data_path(self, suffix: str = "") -> str:
        return f"/services/data/v{self.version}{suffix}"

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, str] | None = None,
        wait: float | None = None,
    ) -> httpx.Response:
        """Un appel d'API authentifié ; `path` part de la racine de l'instance. Un
        jeton refusé (401) est redemandé une fois ; refusé encore, l'appel échoue
        avec `sf_token_revoked` (connexion utilisateur : « reconnecter ») ou
        `sf_session_refused` (compte technique). `wait` : délai, en secondes, propre à cet
        appel (une description groupée est plus longue qu'une vérification)."""
        for _ in range(2):
            token = self._token or await self.login()
            try:
                response = await self._http().request(
                    method,
                    f"{token.instance_url}{path}",
                    headers={
                        "Authorization": f"Bearer {token.access_token}",
                        "Accept": "application/json",
                    },
                    json=json,
                    params=dict(params) if params else None,
                    timeout=REQUEST_TIMEOUT if wait is None else wait,
                )
            except httpx.HTTPError:
                raise DbEngineError(DOMAIN_UNREACHABLE) from None
            self.calls += 1
            found = _LIMIT_INFO.search(response.headers.get("Sforce-Limit-Info", ""))
            if found:
                self.usage = (int(found.group(1)), int(found.group(2)))
            if response.status_code != 401:
                return response
            self._token = None
        raise DbEngineError(TOKEN_REVOKED if self.access.mode == MODE_USER else SESSION_REFUSED)

    async def get_json(self, path: str, params: Mapping[str, str] | None = None) -> Any:
        """`GET` dont on attend un JSON. Lève DbEngineError si l'org refuse."""
        response = await self.request("GET", path, params=params)
        body = _json(response)
        if response.status_code != 200:
            raise DbEngineError(_api_error_code(response.status_code, body))
        return body

    async def _pick_version(self) -> str:
        """La version d'API de la connexion : celle déjà inscrite si l'org la
        propose encore, sinon la version par défaut, sinon la plus récente."""
        body = await self.get_json("/services/data/")
        offered = [
            str(entry["version"])
            for entry in (body if isinstance(body, list) else [])
            if isinstance(entry, dict) and _VERSION.fullmatch(str(entry.get("version") or ""))
        ]
        if not offered:
            raise DbEngineError(UNEXPECTED)
        for wanted in (self.access.api_version, DEFAULT_API_VERSION):
            if wanted and wanted in offered:
                return wanted
        return max(offered, key=float)

    async def identity(self) -> SfIdentity:
        """Vérifie la connexion : obtient un jeton, choisit la version d'API, s'assure
        que l'API répond à ce jeton, puis lit le nom de l'utilisateur et de l'org. Sans
        ces noms (ressource refusée), les identifiants rendus avec le jeton en tiennent
        lieu."""
        token = self._token or await self.login()
        self.version = await self._pick_version()
        # La liste des versions se lit sans jeton : elle ne prouve rien. Un appel à la
        # version retenue, lui, échoue si le jeton ou l'accès à l'API est refusé.
        await self.get_json(self.data_path("/"))
        username = await self._optional_text(
            self.data_path("/chatter/users/me"), ("username", "displayName", "name")
        )
        org_name = await self._optional_text(self.data_path("/connect/organization"), ("name",))
        token = self._token or token
        return SfIdentity(
            username=username,
            user_id=token.user_id,
            org_id=token.org_id,
            org_name=org_name,
            api_version=self.version,
        )

    async def _optional_text(self, path: str, keys: tuple[str, ...]) -> str:
        response = await self.request("GET", path)
        body = _json(response)
        if response.status_code != 200 or not isinstance(body, dict):
            return ""
        for key in keys:
            if isinstance(body.get(key), str) and body[key]:
                return str(body[key])
        return ""

    async def list_objects(self) -> list[dict[str, Any]]:
        """Les objets que l'utilisateur de la connexion voit (`describeGlobal`) :
        structure seulement, aucun enregistrement."""
        body = await self.get_json(self.data_path("/sobjects"))
        entries = body.get("sobjects") if isinstance(body, dict) else None
        if not isinstance(entries, list):
            raise DbEngineError(UNEXPECTED)
        return [entry for entry in entries if isinstance(entry, dict) and entry.get("name")]


def _api_error_code(status: int, body: Any) -> str:
    """Le refus d'un appel d'API, ramené à un code stable."""
    codes = (
        {str(entry.get("errorCode")) for entry in body if isinstance(entry, dict)}
        if isinstance(body, list)
        else set()
    )
    if "REQUEST_LIMIT_EXCEEDED" in codes:
        # Limite de requêtes de l'org atteinte : quota sur 24 heures épuisé, ou trop
        # de requêtes longues en même temps.
        return QUOTA_EXHAUSTED
    if codes & {"API_DISABLED_FOR_ORG", "API_CURRENTLY_DISABLED"} or status == 403:
        return API_DISABLED
    return UNEXPECTED


class SalesforceEngine:
    """Le moteur, au contrat des bases : vérifier, lister les objets visibles,
    décrire son formulaire. Par ce contrat ne passe que le **compte technique**,
    qui n'a besoin que du secret client ; une connexion utilisateur porte un jeton
    de rafraîchissement et passe par `salesforce_service`."""

    def secret_target(self, params: Mapping[str, object]) -> str | None:
        return domain_target(str(params.get("domain") or ""))

    async def verify(self, params: dict[str, str], secret_value: str) -> DbIdentity:
        access = SfAccess.from_params(params, client_secret=secret_value)
        if access.mode != MODE_CLIENT:
            raise DbEngineError(USER_FLOW_REQUIRED)
        async with SalesforceSession(access) as session:
            found = (await session.identity()).as_db_identity()
        # Ce que la connexion garde en clair : l'adresse normalisée et le mode, avec
        # ce que la vérification a appris (org, version d'API).
        details = {**found.details, "domain": access.domain, "mode": access.mode}
        return DbIdentity(found.username, found.server_version, details)

    async def list_structure(self, params: dict[str, str], secret_value: str) -> list[DbTable]:
        access = SfAccess.from_params(params, client_secret=secret_value)
        if access.mode != MODE_CLIENT:
            raise DbEngineError(USER_FLOW_REQUIRED)
        async with SalesforceSession(access) as session:
            return object_tables(await session.list_objects())

    async def read_catalog(
        self,
        params: dict[str, str],
        secret_value: str,
        *,
        schemas: list[str] | None,
        exclusions: list[str] | None,
        query_timeout: float = CATALOG_QUERY_TIMEOUT_SECONDS,
    ) -> CatalogRead:
        # Une org n'a pas de catalogue SQL : sa structure est lue par l'extracteur
        # d'org, dans le format des objets Salesforce.
        return CatalogRead()

    def form_spec(self) -> DbEngineFormSpec:
        return DbEngineFormSpec(
            engine=ENGINE,
            secret_category=SECRET_CATEGORY,
            secret_kind="masked",  # noqa: S106 — forme de saisie, pas un secret
            target_field="domain",
            fields=(
                DbFormField("domain", "text"),
                DbFormField("client_id", "text"),
                DbFormField("mode", "select", default=MODE_CLIENT, options=MODES),
            ),
        )


def object_tables(objects: list[dict[str, Any]]) -> list[DbTable]:
    """Les objets visibles, rangés par famille (le « schéma » d'une org)."""
    return [
        DbTable(schema=classify_family(str(entry["name"])), name=str(entry["name"]))
        for entry in objects
    ]
