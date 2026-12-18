from __future__ import annotations

import uuid
from urllib.parse import unquote, urlparse, urlsplit, urlunsplit

from ossie_studio.forges.base import FORGES


def validate_space(name: str, repo_url: str) -> list[str]:
    """Valide les champs AVANT tout usage ; renvoie des codes de champ. La connexion du
    dépôt se valide à part (`validate_repo_access`)."""
    errors: list[str] = []
    if not name.strip():
        errors.append("space_name_required")
    if not repo_url.strip():
        errors.append("repo_url_required")
    elif not _is_http_url(repo_url.strip()):
        errors.append("repo_url_invalid")
    return errors


def validate_repo_access(connection_id: str, forge: str, url: str, token: str) -> list[str]:
    """Le choix de l'accès au dépôt à la création d'un espace (ticket fd8c350e) : une
    connexion personnelle (identifiant), ou une forge, son adresse et un jeton — l'un ou
    l'autre, jamais les deux."""
    by_connection = bool(connection_id.strip())
    by_token = bool(forge.strip() or url.strip() or token.strip())
    if by_connection and by_token:
        return ["space_access_twice"]
    if by_connection:
        return [] if _is_uuid(connection_id.strip()) else ["connection_required"]
    if not by_token:
        return ["connection_required"]
    errors: list[str] = []
    if forge.strip() not in FORGES:
        errors.append("forge_invalid")
    if not url.strip():
        errors.append("url_required")
    elif not _is_http_url(url.strip()):
        errors.append("url_invalid")
    if not token.strip():
        errors.append("token_required")
    return errors


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _is_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def normalize_repo_url(raw: str) -> str:
    """URL de dépôt sans identifiant intégré (`https://acmecorp@dev.azure.com/…`,
    tel que copié depuis Azure) ni barre finale : le jeton de la connexion fait
    foi, et l'URL doit rester comparable à celle de la forge."""
    url = raw.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme in ("http", "https") and "@" in parts.netloc:
        url = urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]))
    return url


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin_and_segments(url: str) -> tuple[tuple[str, str, int], list[str]] | None:
    """(schéma, hôte, port) et segments du chemin d'une adresse http(s) ; None sinon."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    try:
        port = parts.port or _DEFAULT_PORTS[scheme]
    except ValueError:
        return None
    segments = [s for s in parts.path.split("/") if s]
    return (scheme, parts.hostname.lower(), port), segments


def is_repo_under_connection(repo_url: str, connection_url: str) -> bool:
    """L'adresse du dépôt (déjà passée par `normalize_repo_url`) désigne-t-elle un dépôt
    de la forge de la connexion : même schéma, même hôte, même port, et le chemin de la
    connexion (l'organisation Azure DevOps) en tête de celui du dépôt, suivi d'au moins
    un segment ?

    Règle de sécurité (ticket d1a2c1c4) : git remet le jeton de la connexion à l'hôte
    de cette adresse, quel qu'il soit ; choisir l'adresse reviendrait à choisir qui
    reçoit le jeton. Comparaison par composants analysés, jamais par préfixe de chaîne
    (`https://github.com.exemple.fr` commence comme `https://github.com`). Le chemin se
    compare sans la casse : les forges ne la distinguent pas dans les noms
    d'organisation, et un espace saisi `Org` ne doit pas être refusé pour `org`."""
    repo = _origin_and_segments(repo_url)
    forge = _origin_and_segments(connection_url)
    if repo is None or forge is None or repo[0] != forge[0]:
        return False
    repo_segments, forge_segments = repo[1], forge[1]
    if ".." in repo_segments or len(repo_segments) <= len(forge_segments):
        return False
    head = repo_segments[: len(forge_segments)]
    return [s.lower() for s in head] == [s.lower() for s in forge_segments]


def repo_identity(repo_url: str, connection_url: str, forge: str) -> tuple[object, ...] | None:
    """Ce qui désigne un dépôt quelle que soit la forme de son adresse ; None si
    l'adresse n'est pas sous la connexion (elle ne se compare alors qu'à la lettre).

    Ticket 2636e3cf : la règle « un dépôt, un espace » comparait le texte ; `…/modele`
    et `…/modele.git` (adresse de clone proposée par la liste des dépôts), ou une autre
    casse, rattachaient le même dépôt à deux espaces, qui se remplaçaient leurs
    branches personnelles de publication. Hôte et chemin sans la casse (GitHub, GitLab
    et Azure DevOps ne la distinguent pas), segments décodés, sans `.git` final ; Azure :
    `<org>/_git/<dépôt>` vaut `<org>/<dépôt>/_git/<dépôt>`, comme `repo_name`."""
    if not is_repo_under_connection(repo_url, connection_url):
        return None
    repo = _origin_and_segments(repo_url)
    forge_parts = _origin_and_segments(connection_url)
    assert repo is not None and forge_parts is not None  # garanti par le contrôle ci-dessus
    origin, segments = repo
    cut = len(forge_parts[1])
    head = [s.lower() for s in segments[:cut]]
    rest = [unquote(s).lower() for s in segments[cut:]]
    rest[-1] = rest[-1].removesuffix(".git")
    if forge == "azure_devops" and "_git" in rest:
        at = rest.index("_git")
        name = rest[at + 1] if at + 1 < len(rest) else ""
        project = rest[at - 1] if at > 0 else name
        rest = [*rest[: max(at - 1, 0)], project, "_git", name]
    return (*origin, *head, *rest)
