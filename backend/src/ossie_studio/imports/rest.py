"""Format d'import « API REST » : l'appel (ticket cca4fc61, epic « Imports par API »).

Gael : « On va utiliser le package urban-http pour faire les appels. En appuyant sur le
bouton Tester, on a un test qui se fait et on récupère le JSON qui viendra dans
l'aperçu. » L'appel part **toujours du serveur** (Tester, essai, import) : le secret ne
quitte jamais le serveur.

- **Préremplissage** : les opérations d'un contrat d'import OpenAPI (ou Swagger 2.0)
  viennent d'urban-http (`openapi_to_curl`, paramètres d'exemple du contrat), relues par
  `parse_curl` puis écrites comme requête JSON (`rest_request`) ;
- **Authentification** : le secret choisi est porté par le modèle d'urban-http
  (`AuthSpec`) : un jeton en `Authorization: Bearer`, un identifiant et un mot de passe
  en `Authorization: Basic`, une clé d'API en en-tête ou en paramètre d'URL, un client
  OAuth2 (flux client credentials : le jeton est obtenu, gardé en mémoire dans un cache
  et envoyé en `Authorization: Bearer` ; ticket 9f2bbf44, `api_send`). Les réglages non
  secrets (nom et emplacement de la clé, adresse du jeton…) viennent de la déclaration
  (`api_auth`). Seules les catégories de secret faites pour ces appels sont acceptées
  (`SECRET_AUTH`) : un jeton de forge, un mot de passe de base ou un secret OIDC envoyés à
  une adresse choisie dans un import seraient divulgués à cette adresse ;
- **Appel** : urban-http prépare la requête, `api_send.execute` l'envoie (ticket
  5172f09c) : adresses publiques seulement, aucune redirection suivie (l'en-tête
  `Authorization` partirait vers l'hôte de destination), taille bornée pendant la
  lecture, délai total, pas de mandataire de l'environnement ;
- **Réponse** : JSON attendu, statut 2xx ; sinon un refus nommé (statut et motif, cause
  de l'échec réseau, délai dépassé, réponse non JSON, jeton OAuth2 refusé). Toute
  occurrence du secret dans la réponse (une API qui renvoie les en-têtes reçus) est
  remplacée par `***` avant d'aller plus loin : aperçu, essai, import et messages d'erreur
  n'en voient jamais la valeur. Le jeton OAuth2 obtenu est un secret comme les autres ;
- **Journal applicatif** : méthode, hôte, chemin, statut et durée ; ni en-têtes, ni
  paramètres (une clé d'API peut y être), ni corps ;
- **En deux temps** : `send` fait l'appel (refus réseau, délai, journal), `decode` lit la
  réponse (taille, JSON, masquage). L'import « GraphQL » (`graphql_api`, ticket 28032759)
  reprend les deux et juge la réponse à sa façon (`errors`, `data`) ;
- **Une page à la fois** : `fetch_page` fait un appel et rend une page (`Page`). La
  pagination (ticket 1d19915c) est une boucle commune à REST et GraphQL (`api_pages`) qui
  appelle `fetch_page` page après page ; sans pagination, `call` : un appel, une réponse.
"""

from __future__ import annotations

import base64
import http.client
import json
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlsplit, urlunsplit

import structlog
import yaml
from urban_http import (
    AuthSpec,
    BodySpec,
    ExecuteResult,
    HttpRequestModel,
    HttpResponse,
    OAuth2TokenError,
    RequestOptions,
    auth_secrets,
    openapi_to_curl,
    parse_curl,
)

from ossie_studio.contrats.format import FORMAT_OPENAPI, Contract
from ossie_studio.crypto import SecretValue
from ossie_studio.imports import api_send
from ossie_studio.imports.api_auth import NO_AUTH_SETTINGS, AuthSettings
from ossie_studio.imports.api_send import BlockedHostError, ResponseTooLargeError, execute
from ossie_studio.imports.contracts import version_content_path
from ossie_studio.imports.rest_request import (
    DEFAULT_TIMEOUT_MS,
    RestRequest,
    request_document,
)
from ossie_studio.parsers import openapi
from ossie_studio.secretstore.targets import http_target

log = structlog.get_logger(__name__)

# La réponse d'une API pèse ce qu'un fichier importé peut peser. La borne est appliquée
# pendant la lecture par `api_send` ; `read_json` la revérifie pour un autre exécutant.
MAX_RESPONSE_BYTES = api_send.MAX_RESPONSE_BYTES
# Extrait du corps d'une réponse en erreur, montré pour comprendre le refus.
EXCERPT = 300
MASK = "***"

BEARER = "bearer"
BASIC = "basic"
APIKEY = "apikey"
OAUTH2 = "oauth2"
# Catégories de secret qu'un import par API (« API REST », « GraphQL ») peut utiliser, et
# comment urban-http les porte ; l'écran en tire la liste des secrets et le curl. Une autre
# catégorie est refusée (`import_rest_secret_unsupported`). Ces quatre-là seulement
# (ticket 9f2bbf44) : tout autre secret partirait vers une adresse choisie dans un import.
SECRET_AUTH: dict[str, str] = {
    "api_token": BEARER,
    "api_basic": BASIC,
    "api_key": APIKEY,
    "api_oauth2_client": OAUTH2,
}


def secret_targets(category: str, url: str, settings: AuthSettings) -> list[str | None]:
    """Où part le secret d'un import par API (faille H4, `secretstore/targets.py`) :
    l'origine de l'API appelée (les pages suivantes restent sur cette origine,
    `api_pages`). Un client OAuth2 part d'abord au point d'accès du jeton, puis le jeton
    obtenu avec lui part vers l'API : les deux origines doivent être des cibles."""
    targets = [http_target(url)]
    if SECRET_AUTH.get(category) == OAUTH2:
        targets.append(http_target(settings.token_url))
    return targets


class RestError(Exception):
    """Refus nommé d'un appel : `code` stable, `status` HTTP pour l'écran, `detail`
    les paramètres du message (jamais la valeur du secret)."""

    def __init__(self, code: str, status: int = 502, **detail: object) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail


# --- Authentification -----------------------------------------------------------------------


def _incomplete(category: str, field: str) -> RestError:
    return RestError("import_api_auth_incomplete", 422, category=category, field=field)


def auth_for(
    category: str, value: SecretValue, settings: AuthSettings = NO_AUTH_SETTINGS
) -> AuthSpec:
    """Le secret porté par urban-http : jeton → Bearer ; `identifiant:mot de passe` →
    Basic ; clé d'API → en-tête ou paramètre nommé par les réglages (`settings`, lus dans
    la déclaration) ; `identifiant du client:secret du client` → OAuth2 client credentials,
    avec l'adresse du jeton, la portée et l'audience des réglages. Catégorie hors
    `SECRET_AUTH` → RestError « import_rest_secret_unsupported » ; réglage exigé par la
    catégorie absent (nom de la clé, adresse du jeton) → « import_api_auth_incomplete »."""
    kind = SECRET_AUTH.get(category)
    if kind is None:
        raise RestError("import_rest_secret_unsupported", 422, category=category)
    if kind == APIKEY and not settings.name:
        raise _incomplete(category, "auth.name")
    if kind == OAUTH2 and not settings.token_url:
        raise _incomplete(category, "auth.token_url")
    clear = value.reveal()
    if kind == BEARER:
        return AuthSpec(kind="bearer", token=clear)
    if kind == APIKEY:
        location = "query" if settings.location == "query" else "header"
        return AuthSpec(kind="apikey", name=settings.name, location=location, value=clear)
    if kind == OAUTH2:
        client_id, _, client_secret = clear.partition(":")
        return AuthSpec(
            kind="oauth2-client-credentials",
            token_url=settings.token_url,
            client_id=client_id,
            client_secret=client_secret,
            scope=settings.scope or None,
            audience=settings.audience or None,
            client_auth="body" if settings.client_auth == "body" else "basic",
        )
    user, _, password = clear.partition(":")
    return AuthSpec(kind="basic", username=user, password=password)


def _pair(left: str | None, right: str | None) -> list[str]:
    """Une paire `a:b` envoyée en Basic, et son encodage base64."""
    pair = f"{left or ''}:{right or ''}"
    return [pair, base64.b64encode(pair.encode()).decode("ascii")]


def secret_forms(auth: AuthSpec | None, access_token: str | None = None) -> list[str]:
    """Les formes sous lesquelles le secret peut revenir dans une réponse, un curseur ou
    une adresse : les valeurs secrètes que rend urban-http (`auth_secrets` : jeton, clé,
    mot de passe et forme Basic, secret du client), la paire Basic, le jeton OAuth2 obtenu
    (`access_token`, connu après l'appel) ; chacune aussi échappée comme en JSON et encodée
    comme dans une URL (une clé portée en paramètre revient dans l'adresse de la page
    suivante qu'une API annonce)."""
    values: list[str] = list(auth_secrets(auth)) if auth is not None else []
    if auth is not None and auth.kind == "basic":
        values += _pair(auth.username, auth.password)
    if auth is not None and auth.kind == "oauth2-client-credentials":
        # Envoyée au point d'accès du jeton (identifiant du client en `Basic`).
        values += _pair(auth.client_id, auth.client_secret)
    if access_token:
        values.append(access_token)
    forms: list[str] = []
    for value in values:
        forms += [
            value,
            json.dumps(value, ensure_ascii=False)[1:-1],
            quote(value, safe=""),
            quote_plus(value, safe=""),
        ]
    # Les plus longues d'abord : la paire avant le mot de passe qu'elle contient.
    return sorted({f for f in forms if f}, key=len, reverse=True)


def scrub_text(text: str, forms: list[str]) -> str:
    for form in forms:
        text = text.replace(form, MASK)
    return text


def scrub(value: Any, forms: list[str]) -> Any:
    """Remplace le secret dans les textes d'une valeur JSON (clés comprises)."""
    if not forms:
        return value
    if isinstance(value, str):
        return scrub_text(value, forms)
    if isinstance(value, list):
        return [scrub(v, forms) for v in value]
    if isinstance(value, dict):
        return {scrub_text(str(k), forms): scrub(v, forms) for k, v in value.items()}
    return value


# --- La requête d'urban-http -----------------------------------------------------------------


def _has(headers: list[tuple[str, str]], name: str) -> bool:
    return any(n.lower() == name.lower() for n, _ in headers)


def full_url(request: RestRequest) -> str:
    """L'adresse appelée : les paramètres `query` ajoutés à l'URL. La requête doit avoir été
    liée à l'adresse de base de sa connexion (`api_pages.bind`) : une requête sans adresse
    ne part pas (ticket 06e4a2f2)."""
    url = request.url
    if not url:
        raise RuntimeError("requête d'import non liée à l'adresse de sa connexion")
    if request.query:
        url += ("&" if urlsplit(url).query else "?") + urlencode(list(request.query))
    return url


def to_model(request: RestRequest, auth: AuthSpec | None) -> HttpRequestModel:
    """La requête JSON en modèle d'urban-http. Les paramètres vont dans l'URL (urban-http
    envoie `url` telle quelle, `query` n'est qu'informatif)."""
    url = full_url(request)
    headers = list(request.headers)
    body: BodySpec | None = None
    if request.body is not None:
        if isinstance(request.body, str):
            text = request.body
        else:
            text = json.dumps(request.body, ensure_ascii=False)
            if not _has(headers, "Content-Type"):
                headers.append(("Content-Type", "application/json"))
        body = BodySpec(kind="raw", text=text)
    return HttpRequestModel(
        method=request.method,
        url=url,
        query=list(request.query),
        headers=headers,
        body=body,
        auth=auth,
        # Pas de redirection suivie (`api_send` n'en suit jamais) : `Authorization`
        # partirait vers l'hôte cible. `timeout_ms` borne l'appel entier.
        options=RequestOptions(timeout_ms=request.timeout_ms, follow_redirects=False),
    )


def shown_target(request: RestRequest) -> str:
    """L'appel tel que le journal le nomme : méthode et adresse, sans paramètres."""
    parts = urlsplit(request.url)
    return f"{request.method} {urlunsplit(parts._replace(query='', fragment=''))}"


# --- L'appel ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class RestResponse:
    status: int
    reason: str
    duration_ms: int
    content_type: str
    # La réponse JSON, le secret masqué ; `content` : la même, en texte.
    data: Any
    content: str = field(repr=False, default="")


@dataclass(frozen=True)
class Exchange:
    """Un appel fait, avant tout contrôle de la réponse (`send`) : ce qu'en lisent
    `call` (API REST) et l'appel GraphQL (`graphql_api`), chacun avec ses règles.
    `forms` : les formes du secret à masquer dans tout ce qui en sort."""

    request: RestRequest
    response: HttpResponse
    duration_ms: int
    forms: list[str] = field(repr=False, default_factory=list)

    @property
    def ok(self) -> bool:
        status: int = self.response.status
        return 200 <= status < 300

    @property
    def content_type(self) -> str:
        return self.response.header("Content-Type") or ""

    def excerpt(self) -> str:
        """Le début du corps, secret masqué : pour comprendre un refus."""
        return scrub_text(self.response.text()[:EXCERPT], self.forms)


def _timeout(request: RestRequest) -> RestError:
    return RestError("import_rest_timeout", timeout_ms=request.timeout_ms)


# Les refus du point d'accès du jeton OAuth2 (codes stables d'urban-http) et ceux de
# l'import qui les traduisent (ticket 9f2bbf44).
TOKEN_ERRORS: dict[str, str] = {
    "oauth2_token_http_error": "import_api_oauth2_token_http_error",
    "oauth2_token_invalid_response": "import_api_oauth2_token_invalid_response",
    "oauth2_token_unreachable": "import_api_oauth2_token_unreachable",
}


def _token_cause(exc: OAuth2TokenError) -> str:
    """La cause d'un refus du point d'accès du jeton (« réponse non JSON », « access_token
    absent », la cause réseau, « délai dépassé »…) : son message, sans le code, le statut
    ni le champ `error`, rendus à part. Ni urban-http ni `api_send` n'y écrivent un secret."""
    parts = str(exc).split(" — ")[1:]
    known = {f"statut {exc.status}" if exc.status is not None else "", exc.error or ""}
    return " — ".join(p for p in parts if p not in known)


def token_error(exc: OAuth2TokenError, auth: AuthSpec | None, forms: list[str]) -> RestError:
    """Le refus nommé d'un jeton OAuth2 non obtenu : l'hôte du point d'accès du jeton, le
    statut et le champ `error` de sa réponse (`invalid_client`…) ou la cause ; aucun appel
    à l'API n'est parti. Masqué par précaution, comme tout ce qui vient d'un serveur."""
    host = urlsplit(auth.token_url or "").hostname or "" if auth is not None else ""
    code = TOKEN_ERRORS.get(exc.code, "import_api_oauth2_token_unreachable")
    detail: dict[str, object] = {"host": host}
    if exc.status is not None:
        detail["http_status"] = exc.status
    if code == "import_api_oauth2_token_http_error":
        detail["error"] = scrub_text(exc.error or "", forms)
    else:
        # Le motif du refus du jeton (détail du paquet, masqué).
        detail["problem"] = scrub_text(_token_cause(exc), forms)
    log.info("import_api_oauth2_token_refused", host=host, code=exc.code, status=exc.status)
    return RestError(code, 502, **detail)


def send(
    request: RestRequest,
    auth: AuthSpec | None,
    *,
    run: Callable[[HttpRequestModel], ExecuteResult] = execute,
) -> Exchange:
    """Fait l'appel décrit (`run` : l'envoi gardé d'`api_send`, remplaçable dans les tests),
    sans juger la réponse. RestError : adresse non publique, réponse trop lourde, délai
    dépassé, hôte injoignable, jeton OAuth2 refusé (`token_error`). Journal applicatif :
    méthode, hôte, chemin, statut et durée. Le jeton
    OAuth2 utilisé (`ExecuteResult.access_token`) rejoint les formes masquées de l'échange :
    une API qui le renverrait ne le montre pas."""
    forms = secret_forms(auth)
    model = to_model(request, auth)
    parts = urlsplit(request.url)
    started = time.monotonic()
    try:
        result = run(model)
    except BlockedHostError as exc:
        # Ticket 5172f09c : l'adresse (celle de la requête, d'une page ou du jeton OAuth2)
        # ne mène pas à une machine publique ; aucune connexion n'a été ouverte. Le refus
        # et le journal nomment l'hôte saisi, jamais l'adresse résolue.
        log.info("import_api_address_forbidden", host=exc.host)
        raise RestError("import_api_address_forbidden", 422, host=exc.host) from None
    except ResponseTooLargeError as exc:
        # La lecture a été abandonnée à la borne, sans charger la réponse (ticket 5172f09c).
        raise RestError("import_rest_too_large", 413, limit=exc.limit) from None
    except OAuth2TokenError as exc:
        raise token_error(exc, auth, forms) from None
    except TimeoutError:
        raise _timeout(request) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise _timeout(request) from None
        cause = scrub_text(str(exc.reason), forms)
        log.info("import_rest_unreachable", host=parts.hostname, cause=cause)
        raise RestError("import_rest_unreachable", host=parts.hostname or "", cause=cause) from None
    except (http.client.HTTPException, OSError, ValueError) as exc:
        cause = scrub_text(str(exc) or type(exc).__name__, forms)
        log.info("import_rest_unreachable", host=parts.hostname, cause=cause)
        raise RestError("import_rest_unreachable", host=parts.hostname or "", cause=cause) from None
    duration = int((time.monotonic() - started) * 1000)
    response = result.response
    if result.access_token:
        forms = secret_forms(auth, result.access_token)
    log.info(
        "import_rest_call",
        method=request.method,
        host=parts.hostname,
        # Une adresse de page suivante (`Link`) vient du serveur : elle peut porter le jeton.
        path=scrub_text(parts.path, forms),
        status=response.status,
        duration_ms=duration,
    )
    return Exchange(request, response, duration, forms)


def status_error(sent: Exchange) -> RestError:
    """Le refus d'un statut hors 2xx : statut, motif, durée, début de la réponse."""
    return RestError(
        "import_rest_status",
        http_status=sent.response.status,
        reason=sent.response.reason,
        duration_ms=sent.duration_ms,
        excerpt=sent.excerpt(),
    )


def read_json(sent: Exchange) -> Any:
    """La réponse JSON telle que l'API l'a rendue, **secret non masqué** : seulement pour
    trouver la page suivante (`api_pages`), jamais montrée. RestError : réponse trop
    lourde ou non JSON."""
    body = sent.response.body
    if len(body) > MAX_RESPONSE_BYTES:
        raise RestError("import_rest_too_large", 413, limit=MAX_RESPONSE_BYTES)
    try:
        return json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise RestError(
            "import_rest_not_json",
            http_status=sent.response.status,
            content_type=sent.content_type,
            excerpt=sent.excerpt(),
        ) from None


def decode(sent: Exchange) -> Any:
    """La réponse JSON, le secret masqué. RestError : réponse trop lourde ou non JSON."""
    return scrub(read_json(sent), sent.forms)


def answer(sent: Exchange, data: Any) -> RestResponse:
    """Ce que rendent Tester, l'essai et l'import : `data` (déjà masquée) et son texte."""
    return RestResponse(
        status=sent.response.status,
        reason=sent.response.reason,
        duration_ms=sent.duration_ms,
        content_type=sent.content_type,
        data=data,
        content=json.dumps(data, ensure_ascii=False, indent=2),
    )


@dataclass(frozen=True)
class Page:
    """Une réponse lue : l'échange (statut, durée, en-têtes) et ses données, secret masqué
    (`data`). `raw` : les mêmes, non masquées, pour trouver la page suivante (un curseur
    qui contiendrait le jeton repart tel quel vers le même hôte) ; jamais montrées."""

    sent: Exchange
    data: Any
    raw: Any = field(repr=False, default=None)


def fetch_page(
    request: RestRequest,
    auth: AuthSpec | None,
    *,
    run: Callable[[HttpRequestModel], ExecuteResult] = execute,
) -> Page:
    """Fait **un** appel (urban-http, `run` remplaçable dans les tests) et rend sa réponse
    JSON. RestError : délai dépassé, hôte injoignable, statut hors 2xx, réponse trop
    lourde ou non JSON."""
    sent = send(request, auth, run=run)
    if not sent.ok:
        raise status_error(sent)
    raw = read_json(sent)
    return Page(sent, scrub(raw, sent.forms), raw)


def call(
    request: RestRequest,
    auth: AuthSpec | None,
    *,
    run: Callable[[HttpRequestModel], ExecuteResult] = execute,
) -> RestResponse:
    """Un appel, une réponse (sans pagination) : la réponse JSON, secret masqué. RestError :
    ceux de `fetch_page`."""
    page = fetch_page(request, auth, run=run)
    return answer(page.sent, page.data)


# --- Les opérations d'un contrat -------------------------------------------------------------


def _document(rel: str, raw: bytes) -> dict[str, Any]:
    """Le contrat chargé, avec les analyseurs de `parsers/openapi.py` (OpenAPI 3.x
    vérifié, Swagger 2.0 lu tel quel)."""
    try:
        if openapi.sniff_contract(rel, raw) == openapi.CONTRACT_SWAGGER:
            # Même lecteur que `load_document` avant que `urban-http` ne déplie le
            # document : ancres imbriquées ou récursives refusées (ticket 6b54d76f).
            doc = openapi.load_yaml(raw.decode("utf-8-sig"))
            if not isinstance(doc, dict):
                raise openapi.OpenApiError("not_openapi")
            return doc
        return openapi.load_document(raw)
    except (UnicodeDecodeError, yaml.YAMLError):
        raise RestError("contract_version_malformed", 422, detail="yaml_invalid") from None
    except openapi.OpenApiError as exc:
        raise RestError("contract_version_malformed", 422, detail=exc.code) from None


def _operation_url(model: HttpRequestModel) -> str:
    """L'adresse d'une opération du contrat, sans ses paramètres : celle du serveur du
    contrat suivie du chemin de l'opération. Une URL de serveur relative (`/api/v1`) reste
    relative."""
    url = str(model.url)
    if url.startswith("http:///"):  # `parse_curl` ajoute « http:// » sans schéma
        url = url[len("http://") :]
    return urlunsplit(urlsplit(url)._replace(query="", fragment=""))


def _request_of(model: HttpRequestModel) -> dict[str, Any]:
    """La requête préremplie : le **chemin** de l'adresse de l'opération (ticket
    06e4a2f2 : l'adresse de base vient de la connexion d'API choisie ; l'écran retire le
    chemin de base de la connexion quand l'adresse du contrat est sous elle, `url` de
    l'opération), les paramètres rangés à part ; le corps JSON lu comme valeur."""
    url = model.url
    if url.startswith("http:///"):
        url = url[len("http://") :]
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    base = parts.path or ""
    body: Any = None
    if model.body is not None and model.body.text is not None:
        body = model.body.text
        content_type = next((v for n, v in model.headers if n.lower() == "content-type"), "")
        if "json" in content_type:
            try:
                body = json.loads(model.body.text)
            except ValueError:
                pass
    return request_document(model.method, base, query, model.headers, body, DEFAULT_TIMEOUT_MS)


def latest_content(root: Path, contract: Contract) -> str:
    """Le fichier de la dernière version disponible d'un contrat d'import (relatif à la
    copie de travail). RestError « contract_version_unavailable » s'il n'y en a pas."""
    rel = next(
        (
            found
            for version in reversed(contract.versions)
            if (found := version_content_path(root, contract, version)) is not None
        ),
        None,
    )
    if rel is None:
        raise RestError("contract_version_unavailable", 422, detail=contract.key)
    return rel


def contract_operations(root: Path, contract: Contract) -> list[dict[str, Any]]:
    """Les opérations (méthode + chemin) de la dernière version disponible d'un contrat
    d'import OpenAPI, chacune avec sa requête JSON préremplie (paramètres d'exemple)."""
    if contract.format != FORMAT_OPENAPI:
        raise RestError("import_rest_contract_not_openapi", 422, key=contract.key)
    rel = latest_content(root, contract)
    doc = _document(rel, (root / rel).read_bytes())
    out: list[dict[str, Any]] = []
    for op in openapi_to_curl(doc):
        parsed = parse_curl(op.curl, {k: str(v) for k, v in op.example_variables.items()})
        if not parsed.requests:
            continue
        out.append(
            {
                "id": f"{op.method} {op.path}",
                "method": op.method,
                "path": op.path,
                "summary": op.summary or "",
                "operation_id": op.operation_id or "",
                # L'adresse complète que décrit le contrat : l'écran en tire le chemin sous
                # l'adresse de base de la connexion choisie.
                "url": _operation_url(parsed.requests[0]),
                "request": _request_of(parsed.requests[0]),
            }
        )
    return out
