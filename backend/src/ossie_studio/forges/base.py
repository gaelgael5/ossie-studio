from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

# Les trois forges couvertes par ce lot. La valeur sert aussi de catégorie de
# secret pour le jeton (cf. secretstore.categories).
FORGES = ("github", "azure_devops", "gitlab")


@dataclass(frozen=True)
class ForgeIdentity:
    """Identité sous laquelle une connexion est authentifiée chez la forge."""

    username: str


@dataclass(frozen=True)
class WriteCheck:
    """Résultat du test d'un jeton personnel sur un dépôt : à quel compte il
    appartient, et s'il peut pousser. `can_write` None = non vérifiable sur
    cette forge (affiché tel quel, jamais deviné)."""

    login: str
    can_write: bool | None


_DEFAULT_PORTS = {"http": 80, "https": 443}


def url_origin_and_segments(url: str) -> tuple[tuple[str, str, int], list[str]] | None:
    """(schéma, hôte, port) et segments du chemin d'une adresse http(s) ; None sinon.
    Schéma et hôte sans la casse, port par défaut écrit comme port absent."""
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


def segments_under(repo_url: str, connection_url: str) -> list[str] | None:
    """Segments du chemin du dépôt qui suivent ceux de la connexion, tels qu'écrits
    dans l'adresse ; None si l'adresse n'est pas sous la connexion (autre schéma, hôte
    ou port, chemin de la connexion absent en tête, `..`, ou rien après lui).

    Seule règle de comparaison des adresses (règle de sécurité du ticket d1a2c1c4, cf.
    `spaces.forms.is_repo_under_connection`) : par composants analysés, jamais par
    préfixe de chaîne ; le chemin de la connexion se compare sans la casse."""
    repo = url_origin_and_segments(repo_url)
    forge = url_origin_and_segments(connection_url)
    if repo is None or forge is None or repo[0] != forge[0]:
        return None
    repo_segments, forge_segments = repo[1], forge[1]
    if ".." in repo_segments or len(repo_segments) <= len(forge_segments):
        return None
    head = repo_segments[: len(forge_segments)]
    if [s.lower() for s in head] != [s.lower() for s in forge_segments]:
        return None
    return repo_segments[len(forge_segments) :]


def repo_path(base_url: str, repo_url: str) -> str:
    """Chemin d'un dépôt (`owner/repo`, `groupe/sous/projet`) à partir de son URL
    de clone et de l'URL de la forge.

    Une adresse sous la connexion se lit par composants, comme à la création de
    l'espace : une autre casse dans l'hôte ou un port par défaut écrit d'un seul côté
    ne laissent plus de schéma, d'hôte ni de port dans le nom envoyé à l'API. Une
    adresse qui n'est pas sous la connexion garde l'ancienne lecture, à la lettre."""
    under = segments_under(repo_url, base_url)
    if under is not None:
        return "/".join(under).removesuffix(".git")
    path = repo_url.strip().rstrip("/")
    base = base_url.strip().rstrip("/")
    if path.startswith(base):
        path = path[len(base) :]
    path = path.strip("/")
    return path.removesuffix(".git")


@dataclass(frozen=True)
class ForgeRepo:
    full_name: str
    url: str


@dataclass(frozen=True)
class ForgeFormSpec:
    """Description du formulaire d'ajout d'une connexion, fournie par la forge :
    de quoi construire sa popup dédiée sans que la page la connaisse. Les textes
    (nom, précision, portées du jeton) sont rendus par l'interface, indexés par
    la clé de forge ; ici on ne porte que la structure."""

    forge: str
    default_url: str  # pré-rempli (ex. https://github.com) ; "" si pas de défaut
    url_required: bool  # True : saisie obligatoire sans défaut (organisation Azure)
    # La catégorie de secret du jeton vaut la clé de forge.


class ForgeError(Exception):
    """Échec de dialogue avec une forge, porté par un code stable.

    Codes : connection_token_invalid, connection_token_scope_insufficient,
    connection_url_unreachable, connection_azure_org_not_found ; pour les pull requests
    (enabler 9200614c) forge_permission_denied, forge_pr_not_found, forge_refused,
    forge_merge_refused, forge_branch_not_found ; pour la surveillance des branches (ticket
    ccb505f1) forge_repo_not_found. Jamais de jeton ni de corps de réponse
    de la forge dans le message (anti-fuite) ; `reason` : la raison courte que donne la
    forge pour un refus (protection de branche, conflit…), nettoyée et bornée.
    """

    def __init__(self, code: str, reason: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason


# Ce que lève la lecture d'un corps qui n'a pas la forme attendue : pas du JSON
# (`ValueError`), champ absent (`KeyError`), liste au lieu d'objet ou l'inverse
# (`TypeError`, `AttributeError`). Une adresse fausse ou un portail de connexion répond
# 200 avec une page HTML : c'est un refus nommé, jamais une erreur 500 (ticket 35a8631e).
MALFORMED_BODY: tuple[type[Exception], ...] = (ValueError, KeyError, TypeError, AttributeError)


def check_listing(response: httpx.Response, *, not_found: str = "forge_permission_denied") -> None:
    """Lève le refus d'une forge sur une liste (dépôts, projets, branches) ; rien si la
    réponse est un succès.

    Ticket 35a8631e : tout statut d'erreur donnait « jeton invalide », qui fait ressaisir
    un jeton bon. Seul un jeton refusé (401, ou 203 et redirection vers la page de
    connexion) le dit ; un 403 (droit, quota) ou un 404 (objet invisible pour ce jeton)
    dit le droit manquant ; le reste, la forge injoignable. Jamais le corps de la réponse
    dans l'erreur (contrat des forges)."""
    status = response.status_code
    if status == 401 or status == 203 or 300 <= status < 400:
        raise ForgeError("connection_token_invalid")
    if status == 403:
        raise ForgeError("forge_permission_denied")
    if status == 404:
        raise ForgeError(not_found)
    if status >= 400:
        raise ForgeError("connection_url_unreachable")


def identity_field(response: httpx.Response, field: str) -> str:
    """L'identité du compte dans la réponse de vérification d'une connexion.

    Ticket cfc6baf5 : l'adresse est une saisie libre ; un site quelconque ou un portail
    de connexion répond 200 avec une page HTML, ou un JSON sans l'identité. C'est une
    adresse qui n'est pas celle de la forge (`connection_url_unreachable`), pas une
    erreur 500 ; une identité vide n'est jamais rendue. Le corps n'entre pas dans
    l'erreur (il peut contenir une page de connexion, voire le jeton en écho)."""
    try:
        value = response.json().get(field)
    except MALFORMED_BODY as exc:
        raise ForgeError("connection_url_unreachable") from exc
    if not isinstance(value, str) or not value.strip():
        raise ForgeError("connection_url_unreachable")
    return value


def listing_body(response: httpx.Response, key: str | None = None) -> list[Any]:
    """La liste que porte une réponse réussie (le corps, ou son champ `key`) ; un corps
    d'une autre forme est un refus nommé (ticket 35a8631e) : un objet vide lu comme une
    liste vide passerait pour « aucun dépôt »."""
    try:
        data = response.json()
    except ValueError as exc:
        raise ForgeError("connection_url_unreachable") from exc
    if key is not None:
        data = data.get(key) if isinstance(data, dict) else None
    if not isinstance(data, list):
        raise ForgeError("connection_url_unreachable")
    return data


@contextmanager
def body_guard() -> Iterator[None]:
    """La lecture d'un corps de réponse réussie : un corps illisible (page HTML d'un
    portail de connexion, corps vide) ou d'une autre forme (`[]`, `{}`, `null`, champ
    absent) est un refus nommé, jamais une erreur 500 (ticket D8, après cfc6baf5 et
    35a8631e). Le corps n'entre pas dans l'erreur (il peut porter le jeton en écho)."""
    try:
        yield
    except MALFORMED_BODY as exc:
        raise ForgeError("connection_url_unreachable") from exc


def read_body[T](response: httpx.Response, build: Callable[[Any], T]) -> T:
    """`build` appliqué au corps JSON d'une réponse réussie, sous `body_guard`."""
    with body_guard():
        return build(response.json())


def read_items[T](
    response: httpx.Response, build: Callable[[Any], T], key: str | None = None
) -> list[T]:
    """Chaque élément de la liste que porte une réponse réussie (`listing_body`), passé
    à `build`, avec la même garde que `read_body`."""
    items = listing_body(response, key)
    with body_guard():
        return [build(item) for item in items]


def json_object(data: Any) -> dict[str, Any]:
    """`data` s'il est un objet JSON ; sinon `TypeError` (un corps d'une autre forme)."""
    if not isinstance(data, dict):
        raise TypeError("objet JSON attendu")
    return data


# --- Pull requests (epic « Publication par branche personnelle », enabler 9200614c) -------

PR_OPEN = "open"
# Au plus autant de branches lues avec leur dernier commit : GitHub demande un appel par
# branche pour la date et l'auteur.
MAX_BRANCH_TIPS = 100
PR_MERGED = "merged"
PR_CLOSED = "closed"
_REASON_MAX = 300


@dataclass(frozen=True)
class PullRequest:
    """Une pull request (merge request chez GitLab) telle que le contrat la rend.
    `id` : l'identifiant à repasser au contrat (numéro GitHub, iid GitLab, identifiant
    Azure) ; `state` : open, merged ou closed ; `url` : la page de la PR sur la forge ;
    `from_fork` : la branche source vit dans un autre dépôt (un fork)."""

    id: str
    number: int
    url: str
    state: str
    source: str
    target: str
    author: str
    title: str
    # Une PR venue d'un fork peut porter le même nom de branche source qu'une branche du
    # dépôt : `source` seul ne dit pas à qui elle est. La publication ne reprend jamais
    # une telle PR à son compte (ticket c0e5d9c0).
    from_fork: bool = False


def forge_reason(response: httpx.Response, token: str) -> str:
    """La raison courte donnée par la forge dans un refus (`message`, ou la première
    erreur), sans jamais le jeton, bornée."""
    try:
        data = response.json()
    except ValueError:
        return ""
    message: object = ""
    if isinstance(data, dict):
        message = data.get("message") or data.get("error") or ""
        errors = data.get("errors")
        if not message and isinstance(errors, list) and errors:
            first = errors[0]
            message = first.get("message", "") if isinstance(first, dict) else first
    if isinstance(message, list):
        message = "; ".join(str(m) for m in message)
    elif isinstance(message, dict):
        message = "; ".join(f"{k}: {v}" for k, v in message.items())
    text = " ".join(str(message).split())
    if token:
        text = text.replace(token, "***")
    return text[:_REASON_MAX]


def pr_error(
    response: httpx.Response,
    token: str,
    *,
    refused: str = "forge_refused",
    refused_statuses: tuple[int, ...] = (400, 405, 406, 409, 422),
    not_found: str = "forge_pr_not_found",
) -> ForgeError:
    """Le refus d'une forge sur une opération de pull request, en code du contrat : jeton
    refusé, droit manquant, objet introuvable, opération refusée (avec la raison de la
    forge), forge injoignable."""
    status = response.status_code
    reason = forge_reason(response, token)
    if status == 401 or status == 203 or 300 <= status < 400:
        return ForgeError("connection_token_invalid")
    if status == 403:
        return ForgeError("forge_permission_denied", reason)
    if status == 404:
        return ForgeError(not_found, reason)
    if status in refused_statuses:
        return ForgeError(refused, reason)
    return ForgeError("connection_url_unreachable")


# --- Branches d'un préfixe et leur dernier commit (ticket 66f3d824) ---------------------


@dataclass(frozen=True)
class BranchTip:
    """Une branche du dépôt et son dernier commit, tels que la forge les donne : `sha`,
    la date du commit (`committed_at`, ISO 8601, celle de la forge) et le nom de son
    auteur. None quand la forge ne les rend pas : l'écran dit « inconnu » plutôt qu'une
    valeur fausse."""

    name: str
    sha: str
    committed_at: str | None = None
    author: str | None = None


# --- Surveillance des branches distantes (ticket ccb505f1) --------------------------------


@dataclass(frozen=True)
class BranchHead:
    """Tête d'une branche lue chez la forge : le dernier commit (`sha`) et, quand la
    forge les donne dans la même réponse, les commits récents de la branche, du plus
    récent au plus ancien (`recent[0] == sha`). Ils servent à compter le retard d'une
    copie locale sans autre appel ; vide quand la forge ne rend que la tête."""

    sha: str
    recent: tuple[str, ...] = ()


def commits_behind(head: BranchHead, known: str | None) -> int | None:
    """Nombre de commits de retard d'une copie au commit `known` : 0 si elle est à la
    tête, le rang de `known` dans les commits récents sinon, None quand la forge ne
    permet pas de le dire (commit hors de la fenêtre, historique réécrit, tête seule)."""
    if not known:
        return None
    if head.sha == known:
        return 0
    try:
        return head.recent.index(known)
    except ValueError:
        return None


class ForgeStrategy(Protocol):
    """Contrat que toute forge implémente. Les écrans et le futur extracteur ne
    parlent qu'à ce contrat, jamais à l'API d'une forge en direct — c'est ce qui
    permet d'ajouter une forge, ou un mode OAuth, sans les toucher."""

    async def verify(self, client: httpx.AsyncClient, url: str, token: str) -> ForgeIdentity:
        """Rend l'identité du compte connecté, ou lève ForgeError."""
        ...

    async def list_repositories(
        self, client: httpx.AsyncClient, url: str, token: str
    ) -> list[ForgeRepo]:
        """Liste tous les dépôts lisibles (pagination gérée de bout en bout)."""
        ...

    async def list_branches(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> list[str]:
        """Liste les noms des branches d'un dépôt (identifié par son full_name).
        Sert à proposer la « branche suivie » d'une source Git."""
        ...

    async def default_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> str | None:
        """Branche par défaut déclarée par la forge pour ce dépôt, ou None si elle
        est inconnue ou illisible (l'appelant se rabat alors sur main / root)."""
        ...

    async def verify_write(
        self, client: httpx.AsyncClient, url: str, repo: str, token: str
    ) -> WriteCheck:
        """Identité du jeton et droit d'écriture sur le dépôt `repo` (chemin), ou
        ForgeError si le jeton est refusé ou la forge injoignable."""
        ...

    def git_username(self) -> str:
        """Identifiant conventionnel passé à git avec le jeton en mot de passe."""
        ...

    def git_clone_url(self, base_url: str, repo: str) -> str:
        """URL de clone d'un dépôt (identifié par son full_name) sous cette forge."""
        ...

    def repo_name(self, base_url: str, repo_url: str) -> str:
        """Nom d'un dépôt pour l'API de la forge (le full_name : `owner/repo`,
        `projet/depot` sur Azure DevOps), tiré de son URL de clone. L'inverse de
        `git_clone_url` : tout appel à l'API (PR, branches, surveillance) passe par là."""
        ...

    def form_spec(self) -> ForgeFormSpec:
        """Décrit le formulaire d'ajout de cette forge (URL par défaut, etc.)."""
        ...

    # --- Pull requests (enabler 9200614c), toujours avec le jeton de la personne -------

    async def open_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        *,
        source: str,
        target: str,
        title: str,
        description: str,
    ) -> PullRequest:
        """Ouvre une PR de la branche `source` vers `target`."""
        ...

    async def get_pull_request(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, pr_id: str
    ) -> PullRequest:
        """Lit une PR : état, branches, auteur, lien."""
        ...

    async def list_pull_requests(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, *, target: str
    ) -> list[PullRequest]:
        """Les PR ouvertes vers la branche `target`, de la plus ancienne à la plus récente."""
        ...

    async def close_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        comment: str | None = None,
    ) -> PullRequest:
        """Ferme une PR sans la fusionner, avec un commentaire facultatif."""
        ...

    async def merge_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        message: str | None = None,
    ) -> PullRequest:
        """Fusionne une PR par l'API de la forge (les protections de branche de la forge
        s'appliquent) ; un refus lève `forge_merge_refused` avec la raison de la forge."""
        ...

    async def delete_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> None:
        """Supprime une branche du dépôt."""
        ...

    async def list_branch_tips(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, prefix: str
    ) -> list[BranchTip]:
        """Les branches du dépôt dont le nom commence par `prefix`, avec leur dernier
        commit (ticket 66f3d824 : les branches de publication abandonnées). Au plus
        `MAX_BRANCH_TIPS` branches, par ordre de nom. Lève ForgeError comme une liste
        (`check_listing`)."""
        ...

    # --- Surveillance des branches distantes (ticket ccb505f1) ----------------------------

    def watch_secret_category(self) -> str | None:
        """Catégorie du secret propre à la surveillance (le jeton de flux GitLab), ou
        None : la surveillance lit la forge avec le jeton de la connexion."""
        ...

    async def branch_head(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> BranchHead:
        """Tête de la branche `branch` du dépôt `repo`, lue avec `token` (celui que
        désigne `watch_secret_category`). Lève ForgeError : connection_token_invalid
        (jeton expiré ou révoqué), forge_permission_denied (sans droit),
        forge_repo_not_found, forge_branch_not_found, connection_url_unreachable."""
        ...
