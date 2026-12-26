from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable
from collections.abc import Set as AbstractSet
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import structlog

from ossie_studio import read_timing
from ossie_studio.read_timing import ALIGN, COPY_LOCK_WAIT, READ_FN, locked, measured_read, step
from ossie_studio.spaces.gitcli import (
    classify,
    crosses_link_entry,
    default_branch,
    git_env,
    link_entries,
    run_git,
    show_revisions,
    tree_blobs,
    write_askpass,
)
from ossie_studio.spaces.railmap import (
    BranchInput,
    CommitInput,
    RailMap,
    VersionAt,
    build_railmap,
)
from ossie_studio.tree_guard import crosses_link_to, names_git_dir, remove_tree

log = structlog.get_logger(__name__)

_T = TypeVar("_T")

# Borne de l'historique chargé pour le diagramme : au-delà, on s'arrête (les
# arêtes vers des parents plus anciens deviennent des amorces « plus bas »).
_RAILMAP_CAP = 5000

WORK_PREFIX = "work/"
_SPACE_DESCRIPTION = "ossie-space.yaml"
# Préfixe reconnaissable : distingue dans l'historique ce qu'a fait Ossie-studio.
_COMMIT_PREFIX = "ossie: "
_UNIT_SEP = "\x1f"
# Une version est un tag annoté « version/<n> » posé sur la tête publiée.
_VERSION_PREFIX = "version/"
_VERSION_RE = re.compile(r"^version/(\d+)$")
_VERSION_TAGS = f"{_VERSION_PREFIX}*"
_VERSION_FETCH_REFSPEC = f"+refs/tags/{_VERSION_PREFIX}*:refs/tags/{_VERSION_PREFIX}*"


async def run_to_end[R](fn: Callable[..., R], *args: object) -> R:
    """`fn(*args)` dans un fil, attendu jusqu'à sa fin même si l'appelant est annulé.

    Ticket cec00d29 : une lecture ou une écriture lourde (un contrat de quelques Mo) sort
    de la boucle d'événements, sous le verrou de la vue que l'appelant tient. Un fil
    Python ne s'interrompt pas : rendre la main à l'annulation libérerait le verrou
    pendant que le fil écrit encore dans la vue. L'annulation est donc différée à la fin
    du fil, puis propagée. Le contexte (`raw_scope`, `writing_under`, mesures) est copié
    dans le fil par `asyncio.to_thread`."""
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.done():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return result


class WorkdirError(Exception):
    """Échec d'un geste git sur une copie de travail, porté par un code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CommitFile:
    status: str  # A, M, D, R…
    path: str
    additions: int | None  # None : fichier binaire
    deletions: int | None


@dataclass(frozen=True)
class CommitDetails:
    """Le détail d'un commit pour le diagramme des versions (Gael, 08/12/2026 : « pour
    chaque commit voir les infos »). Pas d'adresse mail : le nom suffit à l'écran."""

    sha: str
    parents: tuple[str, ...]
    author: str
    date: str
    committer: str
    committed: str
    subject: str
    body: str
    files: tuple[CommitFile, ...]
    files_total: int


# Au-delà, la liste des fichiers d'un commit est tronquée (un import de masse en touche
# des milliers) ; `files_total` dit combien il y en a.
_COMMIT_FILES_CAP = 500
_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")


@dataclass(frozen=True)
class UnpublishedCommit:
    sha: str
    author: str
    date: str
    message: str


@dataclass(frozen=True)
class FileVersion:
    """Une version publiée d'un fichier : le commit, et le chemin du fichier à ce
    commit (il change avec un renommage). `deleted` : le commit supprime le fichier."""

    sha: str
    author: str
    date: str
    message: str
    path: str
    deleted: bool = False


@dataclass(frozen=True)
class PathAuthors:
    """Un fichier à la tête publiée d'une branche : existe-t-il, et l'adresse de l'auteur
    du premier commit qui l'a créé (renommages suivis) et du dernier qui l'a touché. Une
    adresse est None quand le fichier n'existe pas."""

    exists: bool
    first_email: str | None = None
    last_email: str | None = None


@dataclass(frozen=True)
class PathCommit:
    """Commit publié qui touche un répertoire, avec les fichiers changés
    (`A` ajouté, `M` modifié, `D` supprimé, `R…` renommé → nouveau chemin)."""

    sha: str
    author: str
    date: str
    message: str
    files: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Version:
    number: int
    label: str
    commit: str
    author: str
    date: str


@dataclass(frozen=True)
class VersionCreated:
    number: int
    commit: str
    already_exists: bool


@dataclass(frozen=True)
class VersionRestored:
    number: int
    label: str
    already_current: bool
    created: bool
    # Fichiers créés au brouillon que le retour fait perdre (décision de Gael, ticket
    # 35c565de) ; `needs_confirmation` : ils n'ont pas tous été confirmés, rien n'est fait.
    created_lost: tuple[str, ...] = ()
    needs_confirmation: bool = False


@dataclass(frozen=True)
class PublishObject:
    """Un objet à publier : chemin, empreinte de sa base (None = créé), contenu
    (None = supprimé)."""

    path: str
    base_blob: str | None
    content: bytes | None


def write_objects(
    root: Path, objects: list[PublishObject], links: AbstractSet[str] = frozenset()
) -> None:
    """Écrit (ou supprime, contenu None) des objets dans un arbre de travail. Un objet
    dont le chemin passe par un lien symbolique fait refuser le tout
    (`draft_path_invalid`), avant toute écriture. `links` : les entrées de l'arbre que git
    connaît comme des liens (`link_entries`) ; depuis `core.symlinks=false` (ticket
    15e80eea), ils sont extraits en fichiers texte, et écrire dans l'un changerait la cible
    du lien. Supprimer le lien lui-même reste permis."""
    # Règle de sécurité (ticket 280c9dc9) : git recrée dans l'arbre les liens poussés
    # sur la forge ; écrire ou supprimer à travers l'un d'eux touche un fichier du
    # serveur. Contrôlé pour tous les objets avant d'écrire le premier : une
    # publication ne part jamais amputée d'un objet. Refusé ici, alors que la vue du
    # brouillon ignore l'objet (`views._apply`) : rien n'est encore publié, et le refus
    # nommé dit à la personne que son brouillon porte un chemin impubliable.
    # Règle de sécurité (faille C1 du 17/12/2026) : un objet sous un dossier `.git`
    # poserait un dépôt imbriqué, dont git exécute la configuration au `git status` qui
    # suit. Le brouillon le refuse déjà (`validate_draft_path`) ; refusé ici aussi pour un
    # brouillon enregistré avant cette règle.
    linked = [
        obj.path
        for obj in objects
        if names_git_dir(obj.path)
        or crosses_link_to(root, root / obj.path, itself=obj.content is not None)
        or crosses_link_entry(obj.path, links, itself=obj.content is not None)
    ]
    if linked:
        log.warning("publish_refused_link", count=len(linked), path=linked[0])
        raise WorkdirError("draft_path_invalid")
    for obj in objects:
        target = root / obj.path
        if obj.content is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(obj.content)


def _name_status_z(text: str) -> list[tuple[str, str]]:
    """(statut sur une lettre, chemin) d'une sortie `--name-status -z` ; renommage ou
    copie : le nouveau chemin. Ticket 21315876 : en `-z`, git rend les chemins tels
    qu'ils sont dans le dépôt ; sinon il met entre guillemets et échappe en octal ceux
    qui sortent de l'ASCII (et `core.quotePath=false` laisse encore guillemets et
    barres obliques inverses). Ne jamais « déséchapper » à la main."""
    tokens = [t for t in text.split("\0") if t]
    out: list[tuple[str, str]] = []
    i = 0
    while i + 1 < len(tokens):
        code = tokens[i][:1]
        if code in ("R", "C"):
            if i + 2 >= len(tokens):
                break
            out.append((code, tokens[i + 2]))
            i += 3
        else:
            out.append((code, tokens[i + 1]))
            i += 2
    return out


def _log_block(block: str) -> tuple[tuple[str, str, str, str], list[tuple[str, str]]] | None:
    """Un commit d'un `git log -z --name-status` découpé sur `\\x1e` : (en-tête
    sha, auteur, date, sujet ; fichiers). L'en-tête finit à la première fin de ligne."""
    head, _, rest = block.partition("\n")
    head = head.strip("\0")
    if not head.strip():
        return None
    sha, author, date, message = head.split(_UNIT_SEP, 3)
    return (sha, author, date, message), _name_status_z(rest)


def access_code(cause: str) -> str:
    """Le code d'erreur d'une cause git (`classify`)."""
    return _access_code(cause)


async def remote_head_exists(workdir: Path, ref: str, env: dict[str, str]) -> bool:
    """La branche `ref` existe sur la forge, sous ce nom exact.

    Ticket 983e89f0 : l'argument de `git ls-remote` est un motif comparé à la FIN des
    références ; `data` y répondait pour `refs/heads/work/data`, et la branche `data` était
    dite existante (création refusée) ou cherchée là où elle n'est pas. La référence est
    donc demandée en entier, et la sortie comparée exactement : même la forme complète
    reste un motif de fin (`refs/heads/x/refs/heads/data`)."""
    full = f"refs/heads/{ref}"
    code, out, _ = await run_git(["ls-remote", "--heads", "origin", full], workdir, env)
    return code == 0 and any(line.split("\t")[-1] == full for line in out.splitlines())


def _access_code(cause: str) -> str:
    # Les causes d'accès (identifiants, dépôt injoignable) désignent l'accès ;
    # les autres restent une erreur git générique.
    if cause in ("auth_failed", "repo_not_found", "forge_unreachable"):
        return "repo_access_lost"
    return "git_failed"


class WorkdirManager:
    """Copies de travail persistantes : un répertoire par (espace, branche) sur
    le volume de travail, réalignées sur la tête distante à chaque geste, avec
    un verrou par répertoire pour que deux gestes ne se piétinent pas."""

    # Durée de la valeur en cache de la vérification de tête des écrans : dix
    # écrans ouverts ne prennent pas dix fois le verrou de la copie.
    HEAD_FETCH_MIN_SECONDS = 10.0

    def __init__(self, root: Path, *, read_follows_forge: bool = False) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self._root = root
        self._head_cache: dict[str, tuple[float, str]] = {}
        # Lectures sans aller-retour vers la forge (ticket 2daae568, décision de
        # Gael) : seule l'application pousse sur la forge, donc une copie alignée
        # le reste jusqu'à la prochaine publication, qui la réaligne. Avant,
        # chaque lecture refaisait fetch + ls-remote sous le verrou et les 5 à 6
        # lectures d'une page se sérialisaient (pages de 5 à 10 s).
        # `read_follows_forge` : réalignement à chaque lecture (tests qui
        # modifient la forge directement) ; jamais en service.
        self._read_follows_forge = read_follows_forge
        self._aligned: set[str] = set()
        self._clock: Callable[[], float] = time.monotonic
        self._askpass = write_askpass(root)
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def _dir(self, space_id: uuid.UUID, slug: str) -> Path:
        # Une référence git peut contenir « / » (work/data) : un seul niveau de
        # répertoire par branche, « ~ » étant interdit dans un nom de branche.
        return self._root / str(space_id) / slug.replace("/", "~")

    def _internal_dir(self, space_id: uuid.UUID, name: str) -> Path:
        """Dossier d'un usage interne de l'espace (`map`). Il commence par un point,
        qu'un nom de branche ne peut pas porter en tête (`is_valid_git_ref`, règle de
        git) : aucune branche n'a ce dossier pour copie (ticket D24)."""
        return self._root / str(space_id) / f".{name}"

    def _railmap_dir(self, space_id: uuid.UUID, viewed_slug: str | None) -> Path:
        return (
            self._dir(space_id, viewed_slug) if viewed_slug else self._internal_dir(space_id, "map")
        )

    def _env(self, username: str, token: str | None) -> dict[str, str]:
        return git_env(self._root, self._askpass, username, token)

    async def _clone_or_refresh(self, workdir: Path, repo_url: str, env: dict[str, str]) -> None:
        if (workdir / ".git").exists():
            code, _, err = await run_git(["fetch", "-q", "origin"], workdir, env)
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            return
        workdir.parent.mkdir(parents=True, exist_ok=True)
        code, _, err = await run_git(["clone", "-q", repo_url, str(workdir)], self._root, env)
        if code != 0:
            raise WorkdirError(_access_code(classify(err)))

    async def _align_for_read(
        self, workdir: Path, repo_url: str, ref: str, env: dict[str, str], *, force: bool = False
    ) -> None:
        """Copie de lecture alignée sur la tête distante de `ref` (sous le verrou
        de la copie, tenu par l'appelant). Déjà alignée depuis le démarrage du
        service : lue telle quelle, sans contacter la forge. Une modification
        faite sur la forge hors de l'application n'est donc vue qu'à la
        prochaine publication de la branche (ou au redémarrage)."""
        key = str(workdir)
        if (
            not force
            and not self._read_follows_forge
            and key in self._aligned
            and (workdir / ".git").exists()
        ):
            read_timing.note(aligned=False)
            return
        # Réalignement réel (clone, fetch, checkout) : la mesure le distingue du cas courant.
        read_timing.note(aligned=True)
        with step(ALIGN):
            self._aligned.discard(key)
            await self._clone_or_refresh(workdir, repo_url, env)
            if not await self._remote_branch_exists(workdir, ref, env):
                raise WorkdirError("branch_not_found")
            await self._checkout_branch(workdir, ref, env)
            self._aligned.add(key)

    def _forget_aligned(self, workdir: Path) -> None:
        """Geste qui a fetché ou poussé dans cette copie sans la réaligner : la
        lecture suivante la réaligne sur la forge."""
        self._aligned.discard(str(workdir))

    async def _remote_branch_exists(self, workdir: Path, ref: str, env: dict[str, str]) -> bool:
        return await remote_head_exists(workdir, ref, env)

    async def _default_branch(self, workdir: Path, env: dict[str, str]) -> str:
        code, out, err = await run_git(["ls-remote", "--heads", "origin"], workdir, env)
        if code != 0:
            raise WorkdirError(_access_code(classify(err)))
        heads = [line.split("\t")[1].removeprefix("refs/heads/") for line in out.splitlines()]
        if not heads:
            raise WorkdirError("branch_not_found")
        return default_branch(heads)

    async def remote_branches(
        self, space_id: uuid.UUID, repo_url: str, username: str, token: str | None
    ) -> tuple[list[str], str]:
        """Branches présentes sur la forge (triées) et la racine (branche par
        défaut), pour choisir la branche de base parmi l'existant."""
        workdir = self._internal_dir(space_id, "map")
        async with self._lock(str(workdir)):
            env = self._env(username, token)
            await self._clone_or_refresh(workdir, repo_url, env)
            code, out, err = await run_git(["ls-remote", "--heads", "origin"], workdir, env)
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            heads = sorted(
                line.split("\t")[1].removeprefix("refs/heads/") for line in out.splitlines()
            )
            return heads, (default_branch(heads) if heads else "")

    async def create_base_branch(
        self, space_id: uuid.UUID, slug: str, repo_url: str, username: str, token: str | None
    ) -> None:
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            self._forget_aligned(workdir)
            env = self._env(username, token)
            await self._clone_or_refresh(workdir, repo_url, env)
            if await self._remote_branch_exists(workdir, ref, env):
                raise WorkdirError("branch_exists")
            # La base se tire de la racine (branche par défaut du dépôt),
            # déterminée depuis les têtes distantes (le HEAD d'un bare peut être
            # incohérent).
            default = await self._default_branch(workdir, env)
            await run_git(["fetch", "-q", "origin", default], workdir, env)
            await run_git(["checkout", "-q", "-B", ref, "FETCH_HEAD"], workdir, env)
            posed = self._pose_initial_tree(workdir)
            await run_git(["add", "-A"], workdir, env)
            if posed:
                # Ce qu'Ossie vient de poser entre même si le `.gitignore` du dépôt l'ignore
                # (ticket C4) ; seulement lui : la copie peut garder d'autres fichiers.
                await run_git(["add", "-f", "--", *posed], workdir, env)
            code, out, _ = await run_git(["status", "--porcelain"], workdir, env)
            if out.strip():
                await run_git(["commit", "-q", "-m", "Arborescence initiale"], workdir, env)
            code, _, err = await run_git(["push", "-q", "origin", ref], workdir, env)
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            log.info("base_branch_created", space_id=str(space_id), ref=ref)

    async def create_child_branch(
        self,
        space_id: uuid.UUID,
        base_slug: str,
        child_slug: str,
        repo_url: str,
        username: str,
        token: str | None,
    ) -> None:
        base_ref = base_slug
        child_ref = child_slug
        workdir = self._dir(space_id, child_slug)
        async with self._lock(str(workdir)):
            self._forget_aligned(workdir)
            env = self._env(username, token)
            await self._clone_or_refresh(workdir, repo_url, env)
            if not await self._remote_branch_exists(workdir, base_ref, env):
                raise WorkdirError("branch_not_found")
            if await self._remote_branch_exists(workdir, child_ref, env):
                raise WorkdirError("branch_exists")
            # Une fille se tire de la tête de la base, sans commit (pointeur).
            code, _, err = await run_git(["fetch", "-q", "origin", base_ref], workdir, env)
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            code, _, err = await run_git(
                ["push", "-q", "origin", f"FETCH_HEAD:refs/heads/{child_ref}"], workdir, env
            )
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            log.info("child_branch_created", space_id=str(space_id), ref=child_ref)

    async def _checkout_branch(self, workdir: Path, ref: str, env: dict[str, str]) -> None:
        """Aligne la copie de lecture sur la tête distante de `ref`. La copie ne
        porte jamais de commit local (le travail en cours vit dans les brouillons) :
        des commits locaux hérités de l'ancien modèle sont jetés, et journalisés."""
        remote = f"origin/{ref}"
        code, _, _ = await run_git(
            ["rev-parse", "--verify", "--quiet", f"refs/heads/{ref}"], workdir, env
        )
        if code == 0:
            ahead = await self._count_ahead(workdir, ref, env)
            if ahead > 0:
                log.warning(
                    "legacy_local_commits_discarded", workdir=str(workdir), ref=ref, count=ahead
                )
        code, _, err = await run_git(["checkout", "-q", "-B", ref, remote], workdir, env)
        if code != 0:
            raise WorkdirError(_access_code(classify(err)))
        await run_git(["reset", "-q", "--hard", remote], workdir, env)

    @asynccontextmanager
    async def read_copy(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        *,
        force: bool = False,
    ) -> AsyncIterator[tuple[Path, dict[str, str], str]]:
        """Copie de lecture alignée sur la forge, sous son verrou : rend
        (répertoire, environnement git, sha de la tête publiée). `force` :
        réaligne même si la copie vient de l'être."""
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        # Verrou par branche, partagé par tous les utilisateurs : son attente est mesurée.
        async with locked(self._lock(str(workdir)), COPY_LOCK_WAIT):
            env = self._env(username, token)
            await self._align_for_read(workdir, repo_url, ref, env, force=force)
            head = await self._sha(workdir, "HEAD", env) or ""
            yield workdir, env, head

    async def published_head(
        self, space_id: uuid.UUID, slug: str, repo_url: str, username: str, token: str | None
    ) -> str:
        """Sha de la tête publiée, pour que les écrans se rafraîchissent quand elle
        bouge. Au plus une lecture de la copie toutes les HEAD_FETCH_MIN_SECONDS ;
        entre deux, la valeur en cache."""
        key = str(self._dir(space_id, slug))
        cached = self._head_cache.get(key)
        now = self._clock()
        if cached is not None and now - cached[0] < self.HEAD_FETCH_MIN_SECONDS:
            return cached[1]
        # Tête de la copie locale : elle bouge à la publication par
        # l'application, qui la réaligne (pas de fetch, ticket 2daae568).
        async with self.read_copy(space_id, slug, repo_url, username, token) as (_c, _e, head):
            self._head_cache[key] = (now, head)
            return head

    @property
    def root(self) -> Path:
        return self._root

    def copy_dir(self, space_id: uuid.UUID, slug: str) -> Path:
        return self._dir(space_id, slug)

    async def remove_space(self, space_id: uuid.UUID) -> list[str]:
        """Retire du volume les copies d'un espace supprimé (ticket d26bd25a) : ses clones
        par branche et les vues de chaque personne, `<volume>/<espace>/`. Appelé après la
        transaction de suppression ; rend ce qui n'a pas pu être retiré (`remove_tree`)."""
        space_dir = self._root / str(space_id)
        prefix = f"{space_dir}/"
        self._aligned = {key for key in self._aligned if not key.startswith(prefix)}
        self._head_cache = {
            key: value for key, value in self._head_cache.items() if not key.startswith(prefix)
        }
        return await asyncio.to_thread(remove_tree, space_dir)

    def env_for(self, username: str, token: str | None) -> dict[str, str]:
        return self._env(username, token)

    def forget_alignment(self, space_id: uuid.UUID, slug: str) -> None:
        """La branche a bougé sur la forge hors de cette copie (fusion d'une pull
        request par la forge) : la lecture suivante la réaligne."""
        copy = self._dir(space_id, slug)
        self._forget_aligned(copy)
        self._head_cache.pop(str(copy), None)

    def copy_lock(self, space_id: uuid.UUID, slug: str) -> asyncio.Lock:
        """Le verrou de la copie locale d'une branche (deux gestes git ne s'y croisent pas)."""
        return self._lock(str(self._dir(space_id, slug)))

    async def refresh_copy(
        self, space_id: uuid.UUID, slug: str, repo_url: str, username: str, token: str | None
    ) -> Path:
        """La copie locale de la branche, clonée ou mise à jour (`fetch`), sous son verrou
        tenu par l'appelant : l'état réel de la forge (espaces de travail temporaires,
        enabler 7111d6f7). La lecture suivante la réaligne."""
        copy = self._dir(space_id, slug)
        self._forget_aligned(copy)
        await self._clone_or_refresh(copy, repo_url, self._env(username, token))
        return copy

    async def push_objects(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        read_username: str,
        read_token: str | None,
        push_username: str,
        push_token: str,
        objects: list[PublishObject],
        author_name: str,
        author_email: str,
        message: str,
        max_attempts: int = 3,
    ) -> str:
        """Publie des objets en UN commit sur la tête de la branche, poussé avec
        le jeton de la personne (jamais celui de l'espace), sans force. Le commit
        se construit dans un worktree temporaire, supprimé quoi qu'il arrive.
        Push refusé (la branche a bougé hors de l'application) : si aucun des
        objets publiés n'a bougé (empreintes de base), on reconstruit sur la
        nouvelle tête et on repousse ; sinon `branch_changed_conflict`.
        Rend le sha du commit publié."""
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        copy = self._dir(space_id, slug)
        async with self._lock(str(copy)):
            self._forget_aligned(copy)
            read_env = self._env(read_username, read_token)
            push_env = {
                **self._env(push_username, push_token),
                "GIT_AUTHOR_NAME": author_name,
                "GIT_AUTHOR_EMAIL": author_email,
                "GIT_COMMITTER_NAME": author_name,
                "GIT_COMMITTER_EMAIL": author_email,
            }
            for attempt in range(1, max_attempts + 1):
                await self._clone_or_refresh(copy, repo_url, read_env)
                if not await self._remote_branch_exists(copy, ref, read_env):
                    raise WorkdirError("branch_not_found")
                head = await self._sha(copy, f"refs/remotes/origin/{ref}", read_env) or ""
                if await self._objects_moved(copy, head, objects, read_env):
                    raise WorkdirError("branch_changed_conflict")
                sha, pushed, err = await self._commit_and_push(
                    copy, head, ref, objects, message, push_env
                )
                if pushed:
                    # Publication : la copie est réalignée sur la tête qui vient
                    # d'être poussée — c'est la seule récupération dont les
                    # lectures ont besoin (décision de Gael, ticket 2daae568).
                    await self._checkout_branch(copy, ref, read_env)
                    self._aligned.add(str(copy))
                    self._head_cache.pop(str(copy), None)
                    log.info("draft_published", space_id=str(space_id), ref=ref, attempt=attempt)
                    return sha
                low = err.lower()
                if "non-fast-forward" not in low and "fetch first" not in low:
                    cause = classify(err)
                    if cause in ("auth_failed", "write_denied", "branch_protected"):
                        # Le jeton de la personne est refusé (révoqué, sans droit) :
                        # brouillon intact, à corriger dans « Saisir le secret ».
                        raise WorkdirError("publish_credential_rejected")
                    raise WorkdirError(_access_code(cause))
                log.info("publish_retry_after_remote_move", ref=ref, attempt=attempt)
            raise WorkdirError("branch_changed_conflict")

    async def _objects_moved(
        self, copy: Path, head: str, objects: list[PublishObject], env: dict[str, str]
    ) -> bool:
        # Par lots bornés (ticket b74745bf), comme `worktrees.moved`.
        current = await tree_blobs(copy, env, head, [o.path for o in objects])
        return any(current.get(o.path) != o.base_blob for o in objects)

    async def _commit_and_push(
        self,
        copy: Path,
        head: str,
        ref: str,
        objects: list[PublishObject],
        message: str,
        env: dict[str, str],
    ) -> tuple[str, bool, str]:
        # Point en tête : aucun nom de branche ne donne ce dossier (ticket D24).
        tmp = copy.parent / f".{copy.name}.publish-{uuid.uuid4().hex[:8]}"
        await run_git(["worktree", "prune"], copy, env)
        code, _, err = await run_git(
            ["worktree", "add", "-q", "--detach", str(tmp), head], copy, env
        )
        if code != 0:
            raise WorkdirError("git_failed")
        try:
            write_objects(
                tmp, objects, await link_entries(tmp, env, head, [o.path for o in objects])
            )
            # `-f` : un objet écrit par Ossie entre dans le commit même si le `.gitignore`
            # du dépôt l'ignore (ticket C4). Le worktree vient d'être créé : il ne contient
            # que la tête et ces objets.
            await run_git(["add", "-A", "-f"], tmp, env)
            code, _, err = await run_git(["commit", "-q", "-m", message], tmp, env)
            if code != 0:
                raise WorkdirError("git_failed")
            sha = await self._sha(tmp, "HEAD", env) or ""
            code, _, err = await run_git(
                ["push", "-q", "origin", f"HEAD:refs/heads/{ref}"], tmp, env
            )
            return sha, code == 0, err
        finally:
            await run_git(["worktree", "remove", "--force", str(tmp)], copy, env)
            await run_git(["worktree", "prune"], copy, env)

    async def _count_ahead(self, workdir: Path, ref: str, env: dict[str, str]) -> int:
        code, out, _ = await run_git(["rev-list", "--count", f"origin/{ref}..{ref}"], workdir, env)
        if code != 0:
            return 0
        return int(out.strip() or "0")

    async def read_branch(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        read_fn: Callable[[Path], _T],
        *,
        offload: bool = False,
    ) -> _T:
        """Aligne la copie d'une branche de travail sur la forge puis laisse
        `read_fn` lire son arborescence. Ne modifie rien, ne commite pas : c'est
        le pendant en lecture de `commit_to_branch` (pour lister des fichiers
        versionnés, ici les manifestes de sources). `offload` : `read_fn` tourne dans
        un fil, sous le verrou de la copie (voir `run_to_end`)."""
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with (
            measured_read("published_read_branch", space_id=str(space_id), branch=slug),
            locked(self._lock(str(workdir)), COPY_LOCK_WAIT),
        ):
            env = self._env(username, token)
            await self._align_for_read(workdir, repo_url, ref, env)
            with step(READ_FN):
                if offload:
                    return await run_to_end(read_fn, workdir)
                return read_fn(workdir)

    async def review_inputs(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        tree_fn: Callable[[Path], _T],
    ) -> tuple[str, _T]:
        """Entrées d'une revue sur la vue publiée, prises sur **une seule copie
        cohérente** : le sha de HEAD et ce que `tree_fn` lit dans l'arbre (brut et
        assets). Sans brouillon, le brut publié EST le brut lu : rien d'autre à
        relire (ticket docflow aad1d3c6, plus de point de reprise). Lecture seule."""
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with (
            measured_read("published_review_inputs", space_id=str(space_id), branch=slug),
            locked(self._lock(str(workdir)), COPY_LOCK_WAIT),
        ):
            env = self._env(username, token)
            await self._align_for_read(workdir, repo_url, ref, env)
            head_sha = await self._sha(workdir, "HEAD", env) or ""
            with step(READ_FN):
                return head_sha, tree_fn(workdir)

    async def file_history(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        rel_path: str | list[str],
        limit: int = 50,
    ) -> list[UnpublishedCommit]:
        """Historique Git d'un fichier (du plus récent au plus ancien) : les
        versions précédentes d'un schéma `raw`. Plusieurs chemins : les commits
        qui touchent l'un d'eux (un asset et son `.extend.yaml`). Lecture seule."""
        paths = [rel_path] if isinstance(rel_path, str) else list(rel_path)
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            env = self._env(username, token)
            await self._align_for_read(workdir, repo_url, ref, env)
            fmt = _UNIT_SEP.join(["%H", "%an", "%aI", "%s"])
            code, out, err = await run_git(
                ["log", f"--pretty=format:{fmt}", f"--max-count={int(limit)}", "--", *paths],
                workdir,
                env,
            )
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            commits: list[UnpublishedCommit] = []
            for line in out.splitlines():
                if not line.strip():
                    continue
                sha, author, date, message = line.split(_UNIT_SEP, 3)
                commits.append(
                    UnpublishedCommit(sha=sha, author=author, date=date, message=message)
                )
            return commits

    async def path_log(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        rel_path: str,
        limit: int = 200,
    ) -> list[PathCommit]:
        """Commits publiés (du plus récent au plus ancien) qui touchent
        `rel_path`, avec leurs fichiers changés : l'historique de la gouvernance
        pour la page Historique (ticket cf4434da). Lecture seule."""
        ref = slug
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            env = self._env(username, token)
            await self._align_for_read(workdir, repo_url, ref, env)
            fmt = "\x1e" + _UNIT_SEP.join(["%H", "%an", "%aI", "%s"])
            code, out, err = await run_git(
                [
                    "log",
                    "-z",
                    f"--pretty=format:{fmt}",
                    "--name-status",
                    f"--max-count={int(limit)}",
                    "--",
                    rel_path,
                ],
                workdir,
                env,
            )
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            commits: list[PathCommit] = []
            for block in out.split("\x1e"):
                parsed = _log_block(block)
                if parsed is None:
                    continue
                (sha, author, date, message), files = parsed
                commits.append(PathCommit(sha, author, date, message, tuple(files)))
            return commits

    async def path_authors(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        rel_path: str,
    ) -> PathAuthors:
        """Le fichier existe-t-il à la tête publiée, et qui l'a créé et touché en dernier
        (remarques, ticket 1 de l'epic : leurs destinataires proposés). Deux `git log`
        bornés au fichier : le dernier auteur s'arrête au premier commit trouvé ; le
        créateur suit les renommages jusqu'à la création. Lecture seule."""
        async with self.read_copy(space_id, slug, repo_url, username, token) as (
            copy,
            env,
            head,
        ):
            if not head:
                return PathAuthors(exists=False)
            code, _, _ = await run_git(["cat-file", "-e", f"HEAD:{rel_path}"], copy, env)
            if code != 0:
                return PathAuthors(exists=False)
            code, last, _ = await run_git(
                ["log", "-1", "--format=%ae", "HEAD", "--", rel_path], copy, env
            )
            last_email = last.strip() if code == 0 else ""
            code, history, _ = await run_git(
                ["log", "--follow", "--format=%ae", "HEAD", "--", rel_path], copy, env
            )
            lines = [line.strip() for line in history.splitlines() if line.strip()]
            first_email = lines[-1] if code == 0 and lines else ""
        return PathAuthors(True, first_email or None, last_email or None)

    async def file_versions(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        rel_path: str,
    ) -> list[FileVersion]:
        """Les versions publiées d'un fichier (du plus récent au plus ancien), en
        suivant ses renommages : le chemin de chaque version est celui du fichier à ce
        commit (historique des valeurs d'un objet, ticket 173425d1). Lecture seule."""
        ref = slug
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            env = self._env(username, token)
            await self._align_for_read(workdir, repo_url, ref, env)
            fmt = "\x1e" + _UNIT_SEP.join(["%H", "%an", "%aI", "%s"])
            code, out, err = await run_git(
                [
                    "log",
                    "-z",
                    "--follow",
                    f"--pretty=format:{fmt}",
                    "--name-status",
                    "--",
                    rel_path,
                ],
                workdir,
                env,
            )
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
        versions: list[FileVersion] = []
        for block in out.split("\x1e"):
            parsed = _log_block(block)
            if parsed is None:
                continue
            (sha, author, date, message), files = parsed
            status, path = files[-1] if files else ("M", rel_path)
            versions.append(FileVersion(sha, author, date, message, path, status == "D"))
        return versions

    async def files_at(
        self, space_id: uuid.UUID, slug: str, specs: list[tuple[str, str]]
    ) -> dict[tuple[str, str], str | None]:
        """Contenu de fichiers à des commits déjà présents dans la copie (`file_versions`
        les a récupérés), sans fetch ni verrou, comme `local_file_at`."""
        workdir = self._dir(space_id, slug)
        if not (workdir / ".git").exists():
            return dict.fromkeys(specs)
        return await show_revisions(workdir, self._env("", None), specs)

    async def local_file_at(
        self, space_id: uuid.UUID, slug: str, sha: str, rel_path: str
    ) -> str | None:
        """Contenu d'un fichier à un commit déjà présent dans la copie, **sans**
        fetch ni verrou : une lecture d'objet git est sûre pendant qu'un autre
        geste écrit la copie. Pour les lectures à chaque clic (aperçu de
        l'explorateur raw) ; le commit vient de `published_head`, qui l'a récupéré.
        None si la copie, le commit ou le fichier n'existe pas."""
        workdir = self._dir(space_id, slug)
        if not (workdir / ".git").exists():
            return None
        code, out, _ = await run_git(
            ["cat-file", "blob", f"{sha}:{rel_path}"], workdir, self._env("", None)
        )
        return out if code == 0 else None

    async def file_at(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        sha: str,
        rel_path: str,
    ) -> str | None:
        """Contenu d'un fichier à un commit donné (version précédente d'un schéma),
        ou None s'il n'existait pas. Lecture seule."""
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            env = self._env(username, token)
            await self._align_for_read(workdir, repo_url, ref, env)
            code, out, _ = await run_git(["show", f"{sha}:{rel_path}"], workdir, env)
            return out if code == 0 else None

    async def _count(self, workdir: Path, rev_range: str, env: dict[str, str]) -> int:
        code, out, _ = await run_git(["rev-list", "--count", rev_range], workdir, env)
        return int(out.strip() or "0") if code == 0 else 0

    async def divergence(
        self, space_id: uuid.UUID, slug: str, repo_url: str, username: str, token: str | None
    ) -> tuple[int, int]:
        """Rend (commits locaux non publiés, commits dont la forge a avancé) pour
        une branche de travail. Une collecte refuse de tourner quand les deux sont
        non nuls (base périmée)."""
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            self._forget_aligned(workdir)
            env = self._env(username, token)
            await self._clone_or_refresh(workdir, repo_url, env)
            if not await self._remote_branch_exists(workdir, ref, env):
                raise WorkdirError("branch_not_found")
            code, _, _ = await run_git(
                ["rev-parse", "--verify", "--quiet", f"refs/heads/{ref}"], workdir, env
            )
            if code != 0:
                return (0, 0)
            ahead = await self._count(workdir, f"origin/{ref}..{ref}", env)
            behind = await self._count(workdir, f"{ref}..origin/{ref}", env)
            return (ahead, behind)

    async def _remote_version_numbers(self, workdir: Path, env: dict[str, str]) -> list[int]:
        # La forge fait foi : les numéros sont uniques pour tout le dépôt.
        code, out, err = await run_git(
            ["ls-remote", "--tags", "origin", _VERSION_TAGS], workdir, env
        )
        if code != 0:
            raise WorkdirError(_access_code(classify(err)))
        numbers: set[int] = set()
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) != 2:
                continue
            ref = parts[1].removeprefix("refs/tags/").removesuffix("^{}")
            match = _VERSION_RE.match(ref)
            if match:
                numbers.add(int(match.group(1)))
        return sorted(numbers)

    async def _reachable_versions(
        self, workdir: Path, head: str, env: dict[str, str]
    ) -> list[Version]:
        # Synchronise les tags de version puis ne garde que les tags annotés bien
        # formés atteignables depuis la tête (la lignée de la branche).
        await run_git(["fetch", "-q", "origin", _VERSION_FETCH_REFSPEC], workdir, env)
        fmt = _UNIT_SEP.join(
            [
                "%(refname:strip=2)",
                "%(*objectname)",
                "%(taggername)",
                "%(taggerdate:iso-strict)",
                "%(contents:subject)",
            ]
        )
        _, out, _ = await run_git(
            ["for-each-ref", f"--format={fmt}", f"refs/tags/{_VERSION_PREFIX}*"], workdir, env
        )
        versions: list[Version] = []
        for line in out.splitlines():
            if not line.strip():
                continue
            fields = line.split(_UNIT_SEP)
            if len(fields) != 5:
                continue
            name, commit, tagger, date, subject = fields
            match = _VERSION_RE.match(name)
            # Un tag léger (non annoté) n'a pas de commit déréférencé : ignoré.
            if not match or not commit:
                continue
            reach, _, _ = await run_git(["merge-base", "--is-ancestor", commit, head], workdir, env)
            if reach != 0:
                continue
            versions.append(Version(int(match.group(1)), subject, commit, tagger, date))
        versions.sort(key=lambda v: v.number, reverse=True)
        return versions

    async def list_versions(
        self, space_id: uuid.UUID, slug: str, repo_url: str, username: str, token: str | None
    ) -> list[Version]:
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            self._forget_aligned(workdir)
            env = self._env(username, token)
            await self._clone_or_refresh(workdir, repo_url, env)
            if not await self._remote_branch_exists(workdir, ref, env):
                raise WorkdirError("branch_not_found")
            code, head, err = await run_git(
                ["rev-parse", f"refs/remotes/origin/{ref}"], workdir, env
            )
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            return await self._reachable_versions(workdir, head.strip(), env)

    async def tag_version(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        label: str,
        author_name: str,
        author_email: str,
    ) -> VersionCreated:
        """Fige la tête publiée de la branche en un tag annoté « version/<n> ».
        Refuse si des commits locaux ne sont pas publiés, si rien n'a changé
        depuis la dernière version, ou si le numéro a été pris entre-temps."""
        ref = slug  # la clé de branche EST sa référence git (space_branches.git_ref)
        workdir = self._dir(space_id, slug)
        async with self._lock(str(workdir)):
            self._forget_aligned(workdir)
            env = self._env(username, token)
            await self._clone_or_refresh(workdir, repo_url, env)
            if not await self._remote_branch_exists(workdir, ref, env):
                raise WorkdirError("branch_not_found")
            # Une version fige ce que tout le monde voit : pas de commit en attente.
            code, _, _ = await run_git(
                ["rev-parse", "--verify", "--quiet", f"refs/heads/{ref}"], workdir, env
            )
            if code == 0:
                await run_git(["checkout", "-q", ref], workdir, env)
                if await self._count_ahead(workdir, ref, env) > 0:
                    raise WorkdirError("publish_required")
            code, head_out, err = await run_git(
                ["rev-parse", f"refs/remotes/origin/{ref}"], workdir, env
            )
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            head = head_out.strip()
            reachable = await self._reachable_versions(workdir, head, env)
            if reachable:
                latest = reachable[0]
                _, latest_tree, _ = await run_git(
                    ["rev-parse", f"{latest.commit}^{{tree}}"], workdir, env
                )
                _, head_tree, _ = await run_git(["rev-parse", f"{head}^{{tree}}"], workdir, env)
                if latest_tree.strip() == head_tree.strip():
                    if latest.commit == head and latest.label == label:
                        # Rejeu : même tête, même libellé → sans effet, signalé.
                        return VersionCreated(latest.number, head, already_exists=True)
                    raise WorkdirError("nothing_to_version")
            numbers = await self._remote_version_numbers(workdir, env)
            next_n = (max(numbers) + 1) if numbers else 1
            tag = f"{_VERSION_PREFIX}{next_n}"
            message = f"{label}\n\nBranche : {ref}\n"
            tag_env = {
                **env,
                "GIT_COMMITTER_NAME": author_name,
                "GIT_COMMITTER_EMAIL": author_email,
            }
            # Enlève un éventuel tag local périmé du même nom : la forge tranche.
            await run_git(["tag", "-d", tag], workdir, env)
            code, _, err = await run_git(["tag", "-a", tag, "-m", message, head], workdir, tag_env)
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            # Push sans force : si le numéro a été pris entre-temps, refus atomique.
            code, _, err = await run_git(["push", "-q", "origin", f"refs/tags/{tag}"], workdir, env)
            if code != 0:
                await run_git(["tag", "-d", tag], workdir, env)
                low = err.lower()
                if "already exists" in low or "[rejected]" in low or "exists" in low:
                    raise WorkdirError("version_taken")
                raise WorkdirError(_access_code(classify(err)))
            log.info(
                "version_tagged",
                space_id=str(space_id),
                ref=ref,
                number=next_n,
                author=author_name,
            )
            return VersionCreated(next_n, head, already_exists=False)

    async def _sha(self, workdir: Path, ref: str, env: dict[str, str]) -> str | None:
        code, out, _ = await run_git(["rev-parse", "--verify", "--quiet", ref], workdir, env)
        return out.strip() if code == 0 and out.strip() else None

    async def railmap(
        self,
        space_id: uuid.UUID,
        repo_url: str,
        username: str,
        token: str | None,
        branches: list[tuple[str, str, str]],
        viewed_slug: str | None,
        *,
        offset: int = 0,
        limit: int = 200,
    ) -> RailMap:
        """Rassemble les données git (commits, têtes, tags de version, commits
        non publiés de la branche regardée) et délègue le placement au module
        pur `railmap`. `branches` : (référence git, slug, kind) des branches de
        l'espace, dans un ordre stable ; `viewed_slug` : référence de la regardée."""
        # La branche regardée fournit ses commits locaux non publiés ; sinon un
        # répertoire dédié à l'espace suffit.
        workdir = self._railmap_dir(space_id, viewed_slug)
        async with self._lock(str(workdir)):
            self._forget_aligned(workdir)
            env = self._env(username, token)
            await self._clone_or_refresh(workdir, repo_url, env)
            await run_git(["fetch", "-q", "origin", _VERSION_FETCH_REFSPEC], workdir, env)
            default = await self._default_branch(workdir, env)

            root_sha = await self._sha(workdir, f"refs/remotes/origin/{default}", env)
            branch_inputs: list[BranchInput] = []
            if root_sha is not None:
                branch_inputs.append(
                    BranchInput(f"origin/{default}", default, "", "root", root_sha)
                )
            tips: list[str] = [root_sha] if root_sha else []
            unpublished: list[str] = []
            for ref, slug, kind in branches:
                origin_sha = await self._sha(workdir, f"refs/remotes/origin/{ref}", env)
                tip = origin_sha
                if ref == viewed_slug:
                    local_sha = await self._sha(workdir, f"refs/heads/{ref}", env)
                    if local_sha is not None:
                        tip = local_sha
                        if origin_sha is not None and origin_sha != local_sha:
                            _, out, _ = await run_git(
                                ["rev-list", f"origin/{ref}..{ref}"], workdir, env
                            )
                            unpublished = [line for line in out.split() if line]
                if tip is None:
                    # Branche supprimée sur la forge : pas de ligne vivante.
                    continue
                branch_inputs.append(BranchInput(ref, slug, slug, kind, tip))
                tips.append(tip)

            commits = await self._railmap_commits(workdir, tips, env)
            versions = self._railmap_versions(
                await self._railmap_tag_lines(workdir, env), {c.sha for c in commits}
            )
            return build_railmap(
                commits, branch_inputs, versions, unpublished, offset=offset, limit=limit
            )

    async def commit_details(
        self,
        space_id: uuid.UUID,
        repo_url: str,
        username: str,
        token: str | None,
        viewed_slug: str | None,
        sha: str,
    ) -> CommitDetails | None:
        """Le détail d'un commit du diagramme, lu dans la même copie que lui (celle de la
        branche regardée : ses commits non publiés y sont). La copie n'est rafraîchie
        que si le commit n'y est pas encore : un clic ne coûte pas un fetch. None :
        commit inconnu, même après rafraîchissement."""
        if not _SHA_RE.match(sha):
            return None
        workdir = self._railmap_dir(space_id, viewed_slug)
        async with self._lock(str(workdir)):
            env = self._env(username, token)
            if not (workdir / ".git").exists() or not await self._has_commit(workdir, sha, env):
                self._forget_aligned(workdir)
                await self._clone_or_refresh(workdir, repo_url, env)
                if not await self._has_commit(workdir, sha, env):
                    return None
            fmt = _UNIT_SEP.join(["%H", "%P", "%an", "%aI", "%cn", "%cI", "%s", "%b"])
            code, head, err = await run_git(["show", "-s", f"--format={fmt}", sha], workdir, env)
            if code != 0:
                raise WorkdirError(_access_code(classify(err)))
            # Premier parent seulement pour une fusion : ce que la fusion a apporté.
            # `-z` aux deux lectures (ticket 21315876) : sans lui, git met entre
            # guillemets et échappe en octal les chemins non ASCII ; les deux sorties
            # se rapprochent par le chemin, elles doivent l'écrire pareil.
            _, numstat, _ = await run_git(
                ["show", "--first-parent", "--no-renames", "--numstat", "-z", "--format=", sha],
                workdir,
                env,
            )
            _, status, _ = await run_git(
                ["show", "--first-parent", "--no-renames", "--name-status", "-z", "--format=", sha],
                workdir,
                env,
            )
        fields = head.rstrip("\n").split(_UNIT_SEP, 7)
        if len(fields) != 8:
            return None
        full, parents, author, date, committer, committed, subject, body = fields
        statuses = {path: code for code, path in _name_status_z(status)}
        files: list[CommitFile] = []
        for entry in numstat.split("\0"):
            # Le chemin vient en dernier : une tabulation dans le nom reste dans le nom.
            parts = entry.lstrip("\n").split("\t", 2)
            if len(parts) != 3:
                continue
            added, removed, path = parts
            files.append(
                CommitFile(
                    status=statuses.get(path, "M"),
                    path=path,
                    additions=int(added) if added.isdigit() else None,
                    deletions=int(removed) if removed.isdigit() else None,
                )
            )
        return CommitDetails(
            sha=full,
            parents=tuple(parents.split()),
            author=author,
            date=date,
            committer=committer,
            committed=committed,
            subject=subject,
            body=body.strip(),
            files=tuple(files[:_COMMIT_FILES_CAP]),
            files_total=len(files),
        )

    async def _has_commit(self, workdir: Path, sha: str, env: dict[str, str]) -> bool:
        code, _, _ = await run_git(["cat-file", "-e", f"{sha}^{{commit}}"], workdir, env)
        return code == 0

    async def _railmap_commits(
        self, workdir: Path, tips: list[str], env: dict[str, str]
    ) -> list[CommitInput]:
        unique = list(dict.fromkeys(tips))
        if not unique:
            return []
        fmt = _UNIT_SEP.join(["%H", "%P", "%an", "%aI", "%ct", "%s"])
        code, out, err = await run_git(
            ["log", "--topo-order", "-n", str(_RAILMAP_CAP), f"--format={fmt}", *unique],
            workdir,
            env,
        )
        if code != 0:
            raise WorkdirError(_access_code(classify(err)))
        commits: list[CommitInput] = []
        for line in out.splitlines():
            if not line:
                continue
            fields = line.split(_UNIT_SEP)
            if len(fields) != 6:
                continue
            sha, parents, author, date, ts, subject = fields
            commits.append(
                CommitInput(
                    sha=sha,
                    parents=tuple(parents.split()),
                    author=author,
                    date=date,
                    timestamp=int(ts) if ts.isdigit() else 0,
                    subject=subject,
                )
            )
        return commits

    async def _railmap_tag_lines(self, workdir: Path, env: dict[str, str]) -> str:
        fmt = _UNIT_SEP.join(
            ["%(refname:strip=2)", "%(*objectname)", "%(taggername)", "%(contents:subject)"]
        )
        _, out, _ = await run_git(
            ["for-each-ref", f"--format={fmt}", f"refs/tags/{_VERSION_PREFIX}*"], workdir, env
        )
        return out

    def _railmap_versions(self, tag_lines: str, known: set[str]) -> list[VersionAt]:
        versions: list[VersionAt] = []
        for line in tag_lines.splitlines():
            if not line.strip():
                continue
            fields = line.split(_UNIT_SEP)
            if len(fields) != 4:
                continue
            name, commit, tagger, subject = fields
            match = _VERSION_RE.match(name)
            if not match or not commit or commit not in known:
                continue
            versions.append(VersionAt(commit, int(match.group(1)), subject, tagger))
        return versions

    def _pose_initial_tree(self, workdir: Path) -> list[str]:
        """Pose l'arborescence attendue si elle manque ; ne touche jamais à ce qui existe
        déjà. Rend les chemins posés."""
        posed: list[str] = []
        sources = workdir / "sources"
        if not sources.exists():
            sources.mkdir()
            (sources / ".gitkeep").write_text("")
            posed.append("sources/.gitkeep")
        description = workdir / _SPACE_DESCRIPTION
        if not description.exists():
            description.write_text("# Espace Ossie Studio\n")
            posed.append(_SPACE_DESCRIPTION)
        return posed
