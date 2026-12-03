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
que la déclaration puisse le valider sans cycle d'imports.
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


class RestRequestError(Exception):
    """La requête JSON ne convient pas : `code` stable, `field` le champ en cause."""

    def __init__(self, code: str, field: str = "") -> None:
        super().__init__(f"{code}: {field}" if field else code)
        self.code = code
        self.field = field


@dataclass(frozen=True)
class RestRequest:
    method: str
    url: str
    query: tuple[tuple[str, str], ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    # None : pas de corps ; un texte : envoyé tel quel ; autre : envoyé en JSON.
    body: Any = None
    timeout_ms: int = DEFAULT_TIMEOUT_MS


def _invalid(field: str) -> RestRequestError:
    return RestRequestError("import_rest_request_invalid", field)


def _scalar(value: Any, field: str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | int | float):
        return str(value)
    raise _invalid(field)


def _pairs(value: Any, field: str) -> tuple[tuple[str, str], ...]:
    """Des paires `[nom, valeur]`, ou un objet `{nom: valeur}`."""
    if value is None:
        return ()
    if isinstance(value, dict):
        return tuple((str(k), _scalar(v, f"{field}.{k}")) for k, v in value.items())
    if not isinstance(value, list):
        raise _invalid(field)
    out: list[tuple[str, str]] = []
    for rank, pair in enumerate(value):
        if not isinstance(pair, list | tuple) or len(pair) != 2 or not isinstance(pair[0], str):
            raise _invalid(f"{field}[{rank}]")
        out.append((pair[0], _scalar(pair[1], f"{field}[{rank}]")))
    return tuple(out)


def is_http_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.hostname)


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
    url = data.get("url")
    if not isinstance(url, str) or len(url) > _MAX_URL or not is_http_url(url.strip()):
        raise _invalid("url")
    query = _pairs(data.get("query"), "query")
    if any(not name for name, _ in query):
        raise _invalid("query")
    headers = _pairs(data.get("headers"), "headers")
    for rank, (name, value) in enumerate(headers):
        if not _HEADER_NAME.fullmatch(name) or "\n" in value or "\r" in value:
            raise _invalid(f"headers[{rank}]")
        if name.lower() in AUTH_HEADERS:
            raise RestRequestError("import_rest_authorization_header", name)
    options = data.get("options")
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise _invalid("options")
    other = sorted(str(k) for k in options if k not in _OPTIONS)
    if other:
        raise _invalid(f"options.{other[0]}")
    timeout = options.get("timeout_ms", DEFAULT_TIMEOUT_MS)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int)
        or not 0 < timeout <= MAX_TIMEOUT_MS
    ):
        raise _invalid("options.timeout_ms")
    return RestRequest(
        method=method.upper(),
        url=url.strip(),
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
