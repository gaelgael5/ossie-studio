"""La requête JSON d'un import « API REST » (ticket cca4fc61, epic « Imports par API »).

Gael : « En dessous apparaît un JSON de requêtage permettant de faire un appel. » La
requête reprend la forme du modèle de requête d'urban-http (`HttpRequestModel` :
méthode, URL, paramètres `query`, en-têtes `headers` en paires `[nom, valeur]`, corps,
`options`) ; elle est écrite telle quelle dans la déclaration de l'import (`request`).

```json
{
  "method": "GET",
  "url": "https://api.exemple.fr/v1/pays",
  "query": [["limit", "20"]],
  "headers": [["Accept", "application/json"]],
  "body": null,
  "options": {"timeout_ms": 30000}
}
```

- `query` et `headers` : des paires `[nom, valeur]` (la forme d'urban-http, qui garde
  un nom répété) ; un objet `{nom: valeur}` est aussi lu, puis rangé en paires ;
- `body` : absent ou `null` sans corps ; un texte est envoyé tel quel ; une autre
  valeur JSON est envoyée en JSON (`Content-Type: application/json` si l'en-tête
  manque) ;
- `options` : seulement `timeout_ms` (délai de l'appel). Les autres options d'urban-http
  sont refusées : certaines lisent des fichiers du serveur (certificat, netrc, cookies)
  ou détournent l'appel (proxy, résolution, socket Unix) ;
- l'en-tête `Authorization` est refusé : l'authentification vient du **secret** choisi
  à côté (sa référence seulement est écrite), jamais d'une valeur en clair dans la
  requête.

Ce module ne fait aucun appel ; il ne dépend ni de la déclaration ni d'urban-http, pour
que la déclaration puisse le valider sans cycle d'imports. Ses vérifications de l'adresse,
des en-têtes et du délai (`check_url`, `check_headers`, `check_timeout`) servent aussi à
la requête d'un import « GraphQL » (`graphql_request`, ticket 28032759).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
DEFAULT_TIMEOUT_MS = 30_000
MAX_TIMEOUT_MS = 120_000
_KEYS = ("method", "url", "query", "headers", "body", "options")
_OPTIONS = ("timeout_ms",)
# L'authentification passe par le secret choisi, jamais par un en-tête écrit en clair.
AUTH_HEADERS = ("authorization", "proxy-authorization")
# Nom d'en-tête HTTP (RFC 9110, « token »).
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_MAX_URL = 4000


INVALID = "import_rest_request_invalid"
# Code partagé avec « GraphQL » : la règle (et son message) est la même.
AUTHORIZATION_HEADER = "import_rest_authorization_header"


class RestRequestError(Exception):
    """La requête JSON ne convient pas : `code` stable, `field` le champ en cause,
    `detail` d'autres paramètres du message (ligne et colonne d'une erreur de syntaxe
    GraphQL, par exemple)."""

    def __init__(self, code: str, field: str = "", **detail: object) -> None:
        super().__init__(f"{code}: {field}" if field else code)
        self.code = code
        self.field = field
        self.detail = detail


@dataclass(frozen=True)
class RestRequest:
    method: str
    url: str
    query: tuple[tuple[str, str], ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    # None : pas de corps ; un texte : envoyé tel quel ; autre : envoyé en JSON.
    body: Any = None
    timeout_ms: int = DEFAULT_TIMEOUT_MS


def _invalid(field: str, code: str = INVALID) -> RestRequestError:
    return RestRequestError(code, field)


def _scalar(value: Any, field: str, code: str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | int | float):
        return str(value)
    raise _invalid(field, code)


def _pairs(value: Any, field: str, code: str = INVALID) -> tuple[tuple[str, str], ...]:
    """Des paires `[nom, valeur]`, ou un objet `{nom: valeur}`."""
    if value is None:
        return ()
    if isinstance(value, dict):
        return tuple((str(k), _scalar(v, f"{field}.{k}", code)) for k, v in value.items())
    if not isinstance(value, list):
        raise _invalid(field, code)
    out: list[tuple[str, str]] = []
    for rank, pair in enumerate(value):
        if not isinstance(pair, list | tuple) or len(pair) != 2 or not isinstance(pair[0], str):
            raise _invalid(f"{field}[{rank}]", code)
        out.append((pair[0], _scalar(pair[1], f"{field}[{rank}]", code)))
    return tuple(out)


def is_http_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 — sa lecture refuse un port illisible ou hors bornes
    except ValueError:
        return False
    return (
        parts.scheme in ("http", "https")
        and bool(parts.hostname)
        # Ni identifiant ni mot de passe dans l'adresse (ticket 5172f09c) : elle est
        # écrite en clair dans la déclaration ; l'authentification vient du secret choisi.
        and parts.username is None
        and parts.password is None
    )


def is_header_name(name: str) -> bool:
    """Un nom d'en-tête HTTP (RFC 9110, « token ») : sert aussi au nom de l'en-tête d'une
    clé d'API (`api_auth`, ticket 9f2bbf44)."""
    return bool(_HEADER_NAME.fullmatch(name))


def check_url(value: Any, code: str = INVALID) -> str:
    """Une adresse http ou https, avec un hôte ; `code` (champ `url`) sinon."""
    if not isinstance(value, str) or len(value) > _MAX_URL or not is_http_url(value.strip()):
        raise _invalid("url", code)
    return value.strip()


def check_headers(value: Any, code: str = INVALID) -> tuple[tuple[str, str], ...]:
    """Les en-têtes en paires ; un nom invalide ou une valeur sur plusieurs lignes :
    `code`. L'en-tête `Authorization` est refusé (« import_rest_authorization_header ») :
    l'authentification vient du secret choisi."""
    headers = _pairs(value, "headers", code)
    for rank, (name, text) in enumerate(headers):
        if not _HEADER_NAME.fullmatch(name) or "\n" in text or "\r" in text:
            raise _invalid(f"headers[{rank}]", code)
        if name.lower() in AUTH_HEADERS:
            raise RestRequestError(AUTHORIZATION_HEADER, name)
    return headers


def check_timeout(options: Any, code: str = INVALID) -> int:
    """Les options : seulement `timeout_ms` (120 s au plus). Les autres options
    d'urban-http sont refusées (`code`, champ `options.<nom>`)."""
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise _invalid("options", code)
    other = sorted(str(k) for k in options if k not in _OPTIONS)
    if other:
        raise _invalid(f"options.{other[0]}", code)
    timeout = options.get("timeout_ms", DEFAULT_TIMEOUT_MS)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int)
        or not 0 < timeout <= MAX_TIMEOUT_MS
    ):
        raise _invalid("options.timeout_ms", code)
    return timeout


def parse_request(data: Any) -> RestRequest:
    """Lit et vérifie la requête JSON ; RestRequestError sinon (« import_rest_request_invalid »
    avec le champ en cause, « import_rest_authorization_header »)."""
    if not isinstance(data, dict):
        raise _invalid("")
    unknown = sorted(str(k) for k in data if k not in _KEYS)
    if unknown:
        raise _invalid(unknown[0])
    method = data.get("method", "GET")
    if not isinstance(method, str) or method.upper() not in METHODS:
        raise _invalid("method")
    url = check_url(data.get("url"))
    query = _pairs(data.get("query"), "query")
    if any(not name for name, _ in query):
        raise _invalid("query")
    headers = check_headers(data.get("headers"))
    timeout = check_timeout(data.get("options"))
    return RestRequest(
        method=method.upper(),
        url=url,
        query=query,
        headers=headers,
        body=data.get("body"),
        timeout_ms=timeout,
    )


def request_document(
    method: str,
    url: str,
    query: tuple[tuple[str, str], ...] | list[tuple[str, str]] = (),
    headers: tuple[tuple[str, str], ...] | list[tuple[str, str]] = (),
    body: Any = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict[str, Any]:
    """La requête JSON telle qu'on l'écrit (déclaration, préremplissage) : toujours les
    mêmes clés, dans le même ordre ; le corps seulement s'il y en a un."""
    out: dict[str, Any] = {
        "method": method,
        "url": url,
        "query": [[n, v] for n, v in query],
        "headers": [[n, v] for n, v in headers],
    }
    if body is not None:
        out["body"] = body
    out["options"] = {"timeout_ms": timeout_ms}
    return out


def document_of(request: RestRequest) -> dict[str, Any]:
    return request_document(
        request.method,
        request.url,
        request.query,
        request.headers,
        request.body,
        request.timeout_ms,
    )
