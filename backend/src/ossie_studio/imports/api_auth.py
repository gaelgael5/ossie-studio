"""Les réglages **non secrets** de l'authentification d'un import par API (ticket 9f2bbf44,
epic « Imports par API »).

Le format « API REST » et le format « GraphQL » savent authentifier avec quatre catégories
de secret (`rest.SECRET_AUTH`). Deux d'entre elles ont besoin, en plus de la valeur
secrète, de réglages qui ne sont pas secrets ; ils sont écrits dans la déclaration de
l'import, à côté de la référence du secret (`auth`), visibles et modifiables dans l'onglet
Imports :

```yaml
secret: cle-meteo
auth:                         # clé d'API (catégorie « api_key »)
  name: X-API-Key             # nom de l'en-tête ou du paramètre d'URL
  location: header            # header | query
```

```yaml
secret: client-meteo
auth:                         # OAuth2 client credentials (catégorie « api_oauth2_client »)
  token_url: https://auth.exemple.fr/oauth/token
  scope: lecture              # facultative
  audience: https://api.exemple.fr   # facultative
  client_auth: basic          # basic (en-tête Authorization: Basic) | body (formulaire)
```

La valeur de la clé, l'identifiant du client et son secret restent dans le magasin de
secrets ; **jamais une valeur secrète dans `auth`**. Les réglages qui ne servent pas à la
catégorie du secret choisi sont ignorés à l'appel ; ceux qu'elle exige (`name` pour une
clé d'API, `token_url` pour OAuth2) sont vérifiés au moment de l'appel, quand la catégorie
du secret est connue (`rest.auth_for`).

Ce module ne fait aucun appel ; il ne dépend ni de la déclaration ni d'urban-http, pour
que la déclaration puisse le valider sans cycle d'imports (comme `rest_request` et
`pagination`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ossie_studio.imports.rest_request import RestRequestError, check_url, is_header_name

HEADER = "header"
QUERY = "query"
LOCATIONS = (HEADER, QUERY)
# Façon d'envoyer l'identifiant et le secret du client au point d'accès du jeton : en-tête
# `Authorization: Basic` (défaut de la RFC 6749, section 2.3.1) ou corps du formulaire.
CLIENT_BASIC = "basic"
CLIENT_BODY = "body"
CLIENT_AUTHS = (CLIENT_BASIC, CLIENT_BODY)

INVALID = "import_api_auth_invalid"
_KEYS = ("name", "location", "token_url", "scope", "audience", "client_auth")
_MAX_NAME = 200
_MAX_TEXT = 1000


@dataclass(frozen=True)
class AuthSettings:
    # Clé d'API : le nom de l'en-tête ou du paramètre d'URL, et l'emplacement.
    name: str = ""
    location: str = HEADER
    # OAuth2 client credentials : l'adresse du jeton, la portée et l'audience (facultatives),
    # la façon d'envoyer l'identifiant du client.
    token_url: str = ""
    scope: str = ""
    audience: str = ""
    client_auth: str = CLIENT_BASIC


NO_AUTH_SETTINGS = AuthSettings()


def _invalid(field: str) -> RestRequestError:
    return RestRequestError(INVALID, f"auth.{field}" if field else "auth")


def _text(data: dict[str, Any], key: str, limit: int = _MAX_TEXT) -> str:
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit or not value.isprintable():
        raise _invalid(key)
    return value.strip()


def _choice(data: dict[str, Any], key: str, choices: tuple[str, ...], default: str) -> str:
    value = data.get(key)
    if value is None or value == "":
        return default
    if value not in choices:
        raise _invalid(key)
    return str(value)


def parse_auth(data: Any) -> AuthSettings:
    """Lit et vérifie les réglages ; RestRequestError « import_api_auth_invalid » avec le
    champ en cause (`auth.name`…) sinon. Absents (`None`, `{}`) : aucun réglage."""
    if data is None:
        return NO_AUTH_SETTINGS
    if not isinstance(data, dict):
        raise _invalid("")
    unknown = sorted(str(k) for k in data if k not in _KEYS)
    if unknown:
        raise _invalid(unknown[0])
    location = _choice(data, "location", LOCATIONS, HEADER)
    name = _text(data, "name", _MAX_NAME)
    # Un nom d'en-tête suit la RFC 9110 ; un nom de paramètre est encodé dans l'URL, mais
    # sans espace (il serait illisible dans l'écran et dans le curl).
    valid = is_header_name(name) if location == HEADER else not any(c.isspace() for c in name)
    if name and not valid:
        raise _invalid("name")
    token_url = _text(data, "token_url")
    if token_url:
        try:
            token_url = check_url(token_url)
        except RestRequestError:
            raise _invalid("token_url") from None
    return AuthSettings(
        name=name,
        location=location,
        token_url=token_url,
        scope=_text(data, "scope"),
        audience=_text(data, "audience"),
        client_auth=_choice(data, "client_auth", CLIENT_AUTHS, CLIENT_BASIC),
    )


def auth_document(settings: AuthSettings) -> dict[str, Any] | None:
    """Les réglages tels que la déclaration les écrit : toujours les mêmes clés, dans le même
    ordre (l'écran compare ce qu'il montre à ce qui est enregistré). L'emplacement suit le
    nom, la façon d'envoyer l'identifiant suit l'adresse du jeton. None : aucun réglage."""
    out: dict[str, Any] = {}
    if settings.name:
        out["name"] = settings.name
        out["location"] = settings.location
    if settings.token_url:
        out["token_url"] = settings.token_url
        if settings.scope:
            out["scope"] = settings.scope
        if settings.audience:
            out["audience"] = settings.audience
        out["client_auth"] = settings.client_auth
    return out or None
