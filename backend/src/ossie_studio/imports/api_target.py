"""Où part un import par API : l'adresse de base d'une connexion, suivie d'un chemin
(epic 20eafba0, ticket 06e4a2f2).

Décision de Gael (17/12/2026) : un import par API cite une **connexion d'API de son
espace** (adresse de base, authentification, secret) et un **chemin**, jamais une adresse
complète. L'adresse appelée est toujours l'adresse de base suivie du chemin : le secret de
la connexion ne part qu'à l'adresse de base (et, pour un client OAuth2, à l'adresse du
jeton réglée sur la connexion), quel que soit ce qu'écrit la déclaration.

Le chemin est refusé **avant tout appel** quand il pourrait sortir de l'adresse de base :

- une adresse complète (`https://autre.example.org/x`) ou un schéma (`mailto:`) ;
- un chemin qui commence par `//` (adresse relative au schéma : un autre hôte) ;
- une barre oblique inverse (certains lecteurs d'adresse la lisent comme `/`) ;
- un segment `..` ou `.`, y compris encodé (`%2e%2e`, `%252e%252e`, `..%2f`) : le chemin
  est décodé jusqu'à ce qu'il ne change plus avant d'être jugé ;

et il est refusé comme mal formé s'il ne commence pas par `/`, porte `?` ou `#` en clair
(les paramètres vont dans `query`), un espace en clair ou un caractère de contrôle, même
encodé.

Après l'assemblage, l'adresse est relue : même schéma, même hôte, même port, et chemin
sous celui de l'adresse de base, sinon refus. La page suivante d'une pagination par lien
(`api_pages`) est jugée de la même façon (`inside`) avant d'être appelée.

Ce module ne fait aucun appel ; il ne dépend ni de la déclaration ni d'urban-http, ni de
`rest_request`, qui s'en sert pour lire le chemin d'une requête.
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

from ossie_studio.imports.errors import RestRequestError
from ossie_studio.secretstore.destinations import effective_port

# Le chemin sort ou pourrait sortir de l'adresse de base.
OUTSIDE = "import_api_path_outside"
# Le chemin est mal formé (ni `/` en tête, `?`, `#`, espace, caractère de contrôle, trop long).
INVALID = "import_api_path_invalid"
# L'adresse de base d'une connexion d'API ne convient pas.
BASE_INVALID = "api_connection_base_url_invalid"

MAX_PATH = 2000
MAX_BASE = 2000
# Au-delà, un chemin encore encodé est refusé plutôt que décodé sans fin.
_MAX_DECODE = 5


def is_http_url(url: str) -> bool:
    """Une adresse http ou https, avec un hôte, sans identifiant ni mot de passe (ticket
    5172f09c : l'authentification vient du secret de la connexion)."""
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 — sa lecture refuse un port illisible ou hors bornes
    except ValueError:
        return False
    return (
        parts.scheme in ("http", "https")
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
    )


def _decoded(text: str) -> str | None:
    """Le texte décodé jusqu'à ce qu'il ne change plus ; None s'il change encore après
    `_MAX_DECODE` passes."""
    for _ in range(_MAX_DECODE):
        clear = unquote(text)
        if clear == text:
            return text
        text = clear
    return None


def _segments_escape(path: str) -> bool:
    """Le chemin (décodé) a-t-il un segment `.` ou `..`, ou une barre inverse ?"""
    return "\\" in path or any(part in (".", "..") for part in path.split("/"))


def _controls(text: str, *, spaces: bool = True) -> bool:
    """Un caractère de contrôle, ou (`spaces`) un espace : écrit en clair, il doit être
    encodé ; décodé (`%20`), un espace est permis dans un segment."""
    return any(not ch.isprintable() or (spaces and ch.isspace()) for ch in text)


def check_path(value: object, field: str = "path") -> str:
    """Le chemin d'une déclaration, vérifié ; RestRequestError `import_api_path_outside`
    ou `import_api_path_invalid` (champ `field`) sinon. Vide : l'adresse de base même."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or len(value) > MAX_PATH:
        raise RestRequestError(INVALID, field)
    path = value
    head = path.split("/", 1)[0]
    # Une adresse complète ou un schéma (`https:`, `mailto:`) : une autre destination.
    if ":" in head or path.startswith("//") or "\\" in path:
        raise RestRequestError(OUTSIDE, field)
    if not path.startswith("/") or "?" in path or "#" in path or _controls(path):
        raise RestRequestError(INVALID, field)
    clear = _decoded(path)
    if clear is None:
        raise RestRequestError(OUTSIDE, field)
    if clear.startswith("//") or _segments_escape(clear):
        raise RestRequestError(OUTSIDE, field)
    if _controls(clear, spaces=False):
        raise RestRequestError(INVALID, field)
    return path


def check_base_url(value: object) -> str:
    """L'adresse de base d'une connexion d'API : http ou https, un hôte, ni identifiant,
    ni paramètre, ni fragment, ni segment `.`/`..`. Rendue sans `/` final ;
    RestRequestError `api_connection_base_url_invalid` sinon."""
    if not isinstance(value, str):
        raise RestRequestError(BASE_INVALID, "base_url")
    url = value.strip()
    if len(url) > MAX_BASE or not is_http_url(url) or _controls(url):
        raise RestRequestError(BASE_INVALID, "base_url")
    parts = urlsplit(url)
    clear = _decoded(parts.path)
    if parts.query or parts.fragment or "?" in url or "#" in url:
        raise RestRequestError(BASE_INVALID, "base_url")
    if clear is None or _segments_escape(clear):
        raise RestRequestError(BASE_INVALID, "base_url")
    return url.rstrip("/")


def _base_path(base: str) -> str:
    return urlsplit(base).path.rstrip("/")


def inside(url: str, base: str) -> bool:
    """`url` est-elle sous l'adresse de base `base` : même schéma, même hôte, même port,
    chemin égal à celui de la base ou en dessous, sans segment `.`/`..` même encodé ?
    Un port absent vaut celui du schéma (ticket D20b) : `https://hôte:443/…` est sous
    `https://hôte/…`, comme pour la destination d'un secret (`http_destination`)."""
    try:
        target, origin = urlsplit(url), urlsplit(base)
        same_port = effective_port(target.scheme, target.port) == effective_port(
            origin.scheme, origin.port
        )
    except ValueError:
        return False
    if (
        target.scheme != origin.scheme
        or (target.hostname or "").lower() != (origin.hostname or "").lower()
        or not same_port
        or target.username is not None
        or target.password is not None
    ):
        return False
    clear = _decoded(target.path)
    if clear is None or _segments_escape(clear) or clear.startswith("//"):
        return False
    prefix = _base_path(base)
    path = target.path or "/"
    return not prefix or path == prefix or path.startswith(prefix + "/")


def join(base: str, path: str) -> str:
    """L'adresse appelée : l'adresse de base suivie du chemin, relue avant d'être rendue
    (`inside`) ; RestRequestError `import_api_path_outside` si elle sortait de la base."""
    checked = check_path(path)
    url = base.rstrip("/") + checked
    if not inside(url, base):
        raise RestRequestError(OUTSIDE, "path")
    return url


def path_under(url: str, base: str) -> str | None:
    """Le chemin qui, joint à `base`, redonne `url` ; None si `url` n'est pas sous `base`
    ou porte des paramètres (le préremplissage depuis un contrat, ou une adresse collée)."""
    if not inside(url, base):
        return None
    parts = urlsplit(url)
    if parts.query or parts.fragment:
        return None
    rest = parts.path[len(_base_path(base)) :]
    try:
        return check_path(rest)
    except RestRequestError:
        return None
