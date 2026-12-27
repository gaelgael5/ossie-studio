from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
from collections.abc import Set as AbstractSet
from pathlib import Path

from ossie_studio.backup.gate import git_gate

# Le jeton n'est remis à git que par l'environnement de son propre processus
# (credential helper), jamais dans l'URL, un argument ou un fichier.
ASKPASS = (
    "#!/bin/sh\n"
    'case "$1" in\n'
    "  *[Uu]sername*) printf '%s' \"$GIT_USERNAME\" ;;\n"
    "  *) printf '%s' \"$GIT_PASSWORD\" ;;\n"
    "esac\n"
)


def write_askpass(directory: Path) -> Path:
    path = directory / "askpass.sh"
    path.write_text(ASKPASS)
    path.chmod(0o700)
    return path


def git_env(home: Path, askpass: Path | None, username: str, token: str | None) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    if askpass is not None and token is not None:
        env["GIT_ASKPASS"] = str(askpass)
        env["GIT_USERNAME"] = username
        env["GIT_PASSWORD"] = token
    return env


# Décision de Gael du 11/12/2026 (ticket 15e80eea, option B) : git n'écrit jamais de lien
# symbolique dans une vue ni dans le clone d'une source. À la place d'un lien poussé sur la
# forge, il extrait un petit fichier texte qui contient le chemin de la cible, et continue
# de le connaître comme un lien : `git add -A` ne le compte pas comme une modification du
# brouillon. Les gardes de `tree_guard` restent : elles couvrent les vues extraites avant.
# Variable de module : un test peut simuler une telle vue en la vidant.
CHECKOUT_OPTIONS: tuple[str, ...] = ("-c", "core.symlinks=false")

# Seconde garde (ticket b99d19b7) : git ne lance aucun programme que désigne le dépôt où il
# travaille (crochets, moniteur de fichiers), et ne prend pas pour dépôt un dossier qui en
# a la forme sans qu'un `.git` le désigne. Les contrôles de la restauration refusent déjà
# une archive dont un dépôt porterait un tel programme ; ces options tiennent aussi pour un
# dépôt déjà sur le disque et pour une forme que les contrôles n'ont pas prévue. Ossie
# n'installe aucun crochet git et ne travaille dans aucun dépôt nu. Passées sur la ligne de
# commande, elles l'emportent sur les réglages du dépôt, et git les transmet aux commandes
# qu'il lance lui-même sur ce dépôt. Elles ne valent pas pour le dépôt distant : les
# crochets d'une forge restent les siens.
GUARD_OPTIONS: tuple[str, ...] = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "safe.bareRepository=explicit",
)


# Troisième garde (ticket A6-bis, décision de Gael du 27/12/2026) : git ne parle à aucun
# dépôt par un protocole local (chemin, `file://`) ni par une commande (`ext::`), quelle que
# soit l'adresse que portent la copie de travail ou la base. Le serveur ne parle qu'à des
# forges en http(s) : l'adresse d'un espace et celle d'une connexion le sont toujours.
PROTOCOL_GUARD_OPTIONS: tuple[str, ...] = (
    "-c",
    "protocol.file.allow=never",
    "-c",
    "protocol.ext.allow=never",
)

# Interrupteur réservé aux tests, qui simulent une forge par un dépôt posé sur le disque
# (fixture `forge_locale` de `tests/conftest.py`). Ni réglage du serveur ni variable
# d'environnement : en service, il garde toujours cette valeur.
ALLOW_LOCAL_FORGE: bool = False


def git_argv(*args: str) -> list[str]:
    """La ligne de commande de git, toujours avec `GUARD_OPTIONS` et, hors des tests qui
    simulent une forge locale, `PROTOCOL_GUARD_OPTIONS`. Tout lancement de git par le
    serveur passe par ici : `tests/test_git_guard.py` refuse un lancement direct."""
    protocols = () if ALLOW_LOCAL_FORGE else PROTOCOL_GUARD_OPTIONS
    return ["git", *GUARD_OPTIONS, *protocols, *args]


class GitTimeoutError(Exception):
    """git n'a pas rendu dans le délai donné à `run_git` ; son processus a été tué."""


async def run_git(
    args: list[str], cwd: Path, env: dict[str, str], *, time_limit: float | None = None
) -> tuple[int, str, str]:
    """Lance git. `time_limit` (secondes, None : aucun) : au-delà, le processus est tué
    puis attendu, et `GitTimeoutError` est levée. Avec un délai, l'annulation de la tâche
    (« Arrêter la collecte ») tue aussi git avant de se propager.

    Paramètre plutôt que délai par défaut (ticket 3abe7ca7) : les copies de travail des
    espaces partagent cette fonction et gardent leur comportement ; seuls les appels qui
    dépendent d'une forge tierce (descente des sources) bornent leur durée."""
    # Sauvegarde de l'instance (ticket 4bd30611, pièges 5 et 6) : pendant la copie des
    # volumes, une commande sous un dossier sauvegardé attend ici, et la copie attend la
    # fin de celles qui tournent (`backup/gate.py`).
    async with git_gate().command(cwd):
        return await _run_git(args, cwd, env, time_limit)


async def _run_git(
    args: list[str], cwd: Path, env: dict[str, str], time_limit: float | None
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *git_argv(
            # Protocole v0 : la négociation v2 échoue sur le transport local ; v0
            # est universellement supporté.
            "-c",
            "protocol.version=0",
            "-c",
            "user.email=ossie@studio.local",
            "-c",
            "user.name=Ossie Studio",
            *CHECKOUT_OPTIONS,
            *args,
        ),
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # Groupe de processus à part quand un délai est donné : git délègue le transfert
        # à `git-remote-http`, qui garde la connexion et les tubes ; seul le groupe
        # entier peut être tué.
        start_new_session=time_limit is not None,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), time_limit)
    except TimeoutError:
        # Tué puis attendu, jamais seulement abandonné : un git orphelin continuerait
        # d'écrire dans la copie que la tâche suivante va reprendre (ticket 3abe7ca7).
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
        raise GitTimeoutError(args[0] if args else "git") from None
    except asyncio.CancelledError:
        # Collecte arrêtée (décision de Gael, ticket 3abe7ca7) : même garantie que le délai,
        # sinon le verrou de la source serait rendu pendant que git écrit encore la copie.
        # Seulement en mode borné (son propre groupe de processus) : les copies de travail
        # des espaces, sans délai, gardent leur comportement — un git tué en plein commit
        # y laisserait une copie à réparer.
        if time_limit is None:
            raise
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def show_blobs(
    cwd: Path, env: dict[str, str], rev: str, paths: list[str]
) -> dict[str, bytes | None]:
    """Octets de chaque chemin à `rev`, tels quels (None s'il n'y existe pas ; l'index
    des documents garde les empreintes des octets publiés, ticket 00e3c301), en UN seul
    processus `git cat-file --batch` : une vue touche des milliers de fichiers, un
    `git show` par fichier coûterait des dizaines de secondes."""
    if not paths:
        return {}
    proc = await asyncio.create_subprocess_exec(
        *git_argv("cat-file", "--batch"),
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    # Un chemin contenant un saut de ligne casserait le protocole ligne à ligne :
    # il est simplement donné absent.
    asked = [p for p in paths if "\n" not in p]
    out, _ = await proc.communicate("".join(f"{rev}:{p}\n" for p in asked).encode())
    result: dict[str, bytes | None] = dict.fromkeys(paths)
    pos = 0
    for path in asked:
        end = out.index(b"\n", pos)
        header = out[pos:end].decode(errors="replace").split()
        pos = end + 1
        if len(header) == 3 and header[2].isdigit():  # objet trouvé (blob, ou dossier)
            size = int(header[2])
            if header[1] == "blob":
                result[path] = out[pos : pos + size]
            pos += size + 1  # contenu puis saut de ligne final
        # « missing » : une seule ligne, rien à sauter
    return result


_BLOB_SHA = re.compile(r"^[0-9a-f]{4,64}$")

# Octets de chemins par appel de `ls-tree` (ticket b74745bf) : très en dessous d'`ARG_MAX`
# (2 Mio sous Linux, environnement compris), quelle que soit la longueur des chemins.
_LS_TREE_BUDGET = 128 * 1024


async def tree_blobs(cwd: Path, env: dict[str, str], rev: str, paths: list[str]) -> dict[str, str]:
    """Blob de chaque chemin dans l'arbre `rev` (absent : il n'y existe pas).

    Ticket b74745bf : tous les chemins en arguments d'un seul `git ls-tree` dépassaient
    `ARG_MAX` au-delà d'environ 25 000 (« Argument list too long », donc 500 sur la
    lecture des versions et Publier). Lots bornés en octets : un processus par lot, même
    sémantique de chemin qu'avant. Alternative écartée : lister tout l'arbre et filtrer
    en Python, qui changerait le sens d'un chemin de dossier."""
    return {name: sha for _mode, sha, name in await _ls_tree(cwd, env, rev, paths, ["-r"])}


async def _ls_tree(
    cwd: Path, env: dict[str, str], rev: str, paths: list[str], options: list[str]
) -> list[tuple[str, str, str]]:
    """(mode, empreinte, chemin) des entrées de `rev` qui répondent à `paths`, en lots
    bornés en octets (ticket b74745bf). Aucun chemin : aucune entrée."""
    found: list[tuple[str, str, str]] = []
    batch: list[str] = []
    size = 0
    for index, path in enumerate(paths):
        batch.append(path)
        size += len(path.encode()) + 1
        if size < _LS_TREE_BUDGET and index < len(paths) - 1:
            continue
        code, out, _ = await run_git(["ls-tree", *options, "-z", rev, "--", *batch], cwd, env)
        for line in out.split("\0") if code == 0 else []:
            if line:
                meta, name = line.split("\t", 1)
                mode, _kind, sha = meta.split()
                found.append((mode, sha, name))
        batch, size = [], 0
    return found


# Mode git d'un lien symbolique.
LINK_MODE = "120000"


def _with_parents(path: str) -> list[str]:
    """`a/b/c` -> `a`, `a/b`, `a/b/c`."""
    parts = path.split("/")
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


async def link_entries(cwd: Path, env: dict[str, str], rev: str, paths: list[str]) -> set[str]:
    """Entrées de l'arbre `rev` que git enregistre comme liens symboliques, parmi `paths` et
    leurs dossiers parents.

    Depuis `core.symlinks=false` (décision de Gael, ticket 15e80eea), un lien poussé sur la
    forge est extrait en petit fichier texte : seul git sait encore que c'en est un, et il
    garde son mode à `git add`. Écrire dans ce fichier ne crée donc pas un fichier ordinaire
    mais change la cible du lien, que la publication pousserait."""
    asked = list(dict.fromkeys(p for path in paths for p in _with_parents(path)))
    return {
        name for mode, _sha, name in await _ls_tree(cwd, env, rev, asked, []) if mode == LINK_MODE
    }


def crosses_link_entry(path: str, links: AbstractSet[str], *, itself: bool = True) -> bool:
    """`path`, ou l'un de ses dossiers parents, est-il un lien de `links` (rendu par
    `link_entries`) ? `itself=False` : seuls les parents comptent ; supprimer le lien
    lui-même ne passe par aucun lien."""
    chain = _with_parents(path)
    return any(p in links for p in (chain if itself else chain[:-1]))


async def read_blobs(cwd: Path, env: dict[str, str], shas: list[str]) -> dict[str, bytes | None]:
    """Octets de chaque blob désigné par son empreinte (None s'il est absent de la copie,
    ou si ce n'est pas un blob), en UN seul processus `git cat-file --batch` (ticket
    e8ad7ffa : deux `git cat-file blob` par objet du brouillon, sous le verrou de la
    copie, figeaient la branche pour des milliers de fichiers)."""
    # Seules des empreintes hexadécimales sont demandées : `--batch` lit aussi des
    # expressions (`HEAD:chemin`) qui désigneraient autre chose que le blob attendu.
    asked = list(dict.fromkeys(s for s in shas if _BLOB_SHA.fullmatch(s)))
    result: dict[str, bytes | None] = dict.fromkeys(shas)
    if not asked:
        return result
    proc = await asyncio.create_subprocess_exec(
        *git_argv("cat-file", "--batch"),
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, _ = await proc.communicate("".join(f"{sha}\n" for sha in asked).encode())
    pos = 0
    for sha in asked:
        end = out.index(b"\n", pos)
        header = out[pos:end].decode(errors="replace").split()
        pos = end + 1
        if len(header) == 3 and header[2].isdigit():
            size = int(header[2])
            if header[1] == "blob":
                result[sha] = out[pos : pos + size]
            pos += size + 1
        # « missing » ou « ambiguous » : une seule ligne, rien à sauter
    return result


async def show_revisions(
    cwd: Path, env: dict[str, str], specs: list[tuple[str, str]]
) -> dict[tuple[str, str], str | None]:
    """Contenu de chaque fichier `(commit, chemin)` (None s'il n'y existe pas), en UN
    seul processus `git cat-file --batch` : les versions successives d'un fichier
    (historique des valeurs d'un objet, ticket 173425d1)."""
    if not specs:
        return {}
    proc = await asyncio.create_subprocess_exec(
        *git_argv("cat-file", "--batch"),
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    asked = [s for s in specs if "\n" not in s[0] and "\n" not in s[1]]
    out, _ = await proc.communicate("".join(f"{rev}:{path}\n" for rev, path in asked).encode())
    result: dict[tuple[str, str], str | None] = dict.fromkeys(specs)
    pos = 0
    for spec in asked:
        end = out.index(b"\n", pos)
        header = out[pos:end].decode(errors="replace").split()
        pos = end + 1
        if len(header) == 3 and header[2].isdigit():
            size = int(header[2])
            if header[1] == "blob":
                result[spec] = out[pos : pos + size].decode("utf-8", "replace")
            pos += size + 1
    return result


def classify(stderr: str) -> str:
    """Traduit l'erreur git en cause stable (jamais « accès insuffisant »)."""
    s = stderr.lower()
    if "could not resolve host" in s or "connection refused" in s or "unable to access" in s:
        return "forge_unreachable"
    if "authentication failed" in s or "403" in s or "could not read username" in s:
        return "auth_failed"
    if (
        "not found" in s
        or "repository not found" in s
        or "does not exist" in s
        or "404" in s
        or "not a git repository" in s
        or "does not appear to be a git repository" in s
    ):
        return "repo_not_found"
    if "protected" in s and "tag" in s:
        return "tag_protected"
    if "protected" in s or "pre-receive hook declined" in s or "gh006" in s:
        return "branch_protected"
    if "denied" in s or "permission" in s or "write access" in s or "read-only" in s:
        return "write_denied"
    return "git_failed"


def default_branch(heads: list[str]) -> str:
    for candidate in ("main", "master"):
        if candidate in heads:
            return candidate
    return heads[0]
