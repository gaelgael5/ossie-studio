"""Restaurer une instance depuis une archive envoyée (epic 83f763af, ticket 2f779193).

L'archive est celle du ticket 1 (`archive.py`) : des DONNÉES de tables au format texte de
`COPY`, deux volumes en tar, un manifeste écrit en dernier. Elle est envoyée par une personne
et traitée comme une donnée non fiable (piège 1) : rien de ce qu'elle porte ne s'exécute.

**Archive signée** (ticket bc33ae6b) : le compte qui restaure tient `backup:admin`, pas
forcément l'administration ; il ne restaure donc que ce qu'une instance a sauvegardé, tel
quel. Le manifeste est signé avec la clé maîtresse (`manifest_signature`) et porte
l'empreinte de chaque partie : une archive sans signature valable, ou dont une partie ne
correspond plus à son empreinte signée, est refusée avant tout changement (`plan_archive`,
puis les contrôles d'empreinte). La signature ne dit ni l'âge de l'archive ni l'instance :
une sauvegarde plus ancienne, ou celle d'une autre instance qui tient la même clé maîtresse,
se restaure.

Ce module fait le travail ; `restore_job.py` l'orchestre dans l'application (arrêt des tâches
de fond, bascule, reprise). Ordre, et pourquoi :

1. **Contrôles** (`inspect_archive`, `db_inspect`) : manifeste, empreinte de chaque partie,
   clé maîtresse, version de schéma, compte administrateur, place sur le disque, chemins et
   dépôts Git des volumes. Tous passent avant que quoi que ce soit change (interdit du
   ticket).
2. **Extraction des volumes** dans `.restauration/<volume>/nouveau`, à l'intérieur de
   chaque volume (piège 8 : un volume Docker est un point de montage, il ne se renomme pas ;
   un renommage n'est atomique qu'au sein d'un même système de fichiers).
3. **Base, en UNE transaction** (`db_restore`) : objets de l'application supprimés,
   migrations DE CETTE INSTANCE rejouées jusqu'à la version de l'archive, lignes chargées par
   `COPY FROM`, séquences remises, migrations suivantes appliquées, sessions révoquées,
   ligne d'audit. PostgreSQL rend le DDL transactionnel : un échec, ou un arrêt brutal du
   processus, annule tout et laisse la base d'avant. Écarté : un schéma temporaire renommé à
   la fin, qui demande de créer et de renommer des schémas, droit qu'un rôle de base
   externe n'a pas forcément (piège 19), pour la même atomicité.
4. **Échange des volumes**, seulement après la validation de la base : chaque ancien
   sous-dossier part dans `.restauration/<volume>/ancien`, puis chaque nouveau prend sa
   place. Deux fois la place est demandée (vérifiée aux contrôles).
5. **Ménage** : copies de travail temporaires vidées et `git worktree prune` (piège 15),
   code des sources effacé (piège 16).

**Reprise après un arrêt brutal** (piège 9) : le fichier témoin `en-cours`, dans le
dossier de restauration du volume de travail (jamais restauré, jamais sauvegardé), dit où
en était la restauration. La ligne d'audit de la restauration, écrite DANS la transaction
de la base, dit si la base a basculé : si oui, l'échange des volumes est mené au bout (les
volumes extraits sont complets, l'extraction précède la base) ; sinon rien n'a changé et
l'extraction est jetée. `recover` est appelée au démarrage, avant les migrations.

**Risque restant** (piège 1) : l'archive porte des données que l'application croira, à
commencer par les comptes et leurs empreintes de mot de passe. Seul un compte de la capacité
`backup:admin` peut l'envoyer, et il remplace l'instance entière : c'est un geste
d'administrateur, comme la saisie directe en base. Les dépôts Git sont le seul contenu qui
pourrait s'exécuter (crochets, réglages qui lancent une commande) : ils sont refusés
(`check_git_config`, `_HOOK`), comme ce qui ferait lire à git ses réglages et ses crochets
ailleurs que dans le dossier `.git` contrôlé (`_check_git`, `finish_repositories`). Seuls les
dossiers d'espaces sont extraits à la racine du volume de travail, qui sert de `HOME` à git
(un `.gitconfig` y serait lu par toutes les commandes). Seconde garde : les commandes git du
serveur ne lancent aucun programme désigné par un dépôt (`spaces/gitcli.py`,
`GUARD_OPTIONS`).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import tarfile
import uuid
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import IO, Any

import asyncpg
import structlog

from ossie_studio.audit.service import CREATED, AuditEntry, record
from ossie_studio.backup.archive import (
    FORMAT,
    FORMAT_VERSION,
    MANIFEST,
    RESTORE_DIRNAME,
    key_check,
    signature_matches,
)
from ossie_studio.backup.tables import db_list_tables
from ossie_studio.config import Settings
from ossie_studio.db.migrate import (
    REWORDED,
    Migration,
    db_apply_migration,
    db_ensure_tracking_table,
    file_load_migrations,
)
from ossie_studio.models import User
from ossie_studio.tree_guard import is_git_dir_name

log = structlog.get_logger(__name__)

# Verrou consultatif PostgreSQL des restaurations (piège 7) : vu de tout processus du
# backend, et rendu par le serveur si le processus meurt. La restauration prend AUSSI celui
# des sauvegardes : pas de sauvegarde pendant qu'on remplace ce qu'elle lirait.
RESTORE_LOCK_KEY = 0x0551E_BAC_0002

AUDIT_OBJECT_TYPE = "restore"
CHUNK_BYTES = 1024 * 1024
# Un manifeste raisonnable : la liste des fichiers des volumes y est, mais pas le contenu.
# Au-delà, il n'est pas lu (mémoire du serveur).
MANIFEST_MAX_BYTES = 256 * 1024 * 1024
# Un réglage Git se lit en entier pour être vérifié : borne contre un fichier énorme.
GIT_CONFIG_MAX_BYTES = 1024 * 1024
# Place gardée libre en plus de ce que la restauration écrit.
DISK_MARGIN_BYTES = 64 * 1024 * 1024

# Le mot à taper pour confirmer, dans l'une ou l'autre langue de l'écran.
CONFIRMATION_WORDS = frozenset({"RESTAURER", "RESTORE"})

_VOLUMES = ("work", "snapshots")
_TABLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# Les fichiers de réglage d'un dépôt que git lit (`.git/config`, et ceux d'une copie liée).
_GIT_CONFIG = re.compile(r"(^|/)\.git/(config|config\.worktree|worktrees/[^/]+/config\.worktree)$")
# Un crochet actif : git l'exécute. Seuls les exemples (`*.sample`) sont admis.
_HOOK = re.compile(r"(^|/)\.git/hooks/[^/]+$")
# Le seul renvoi `commondir` admis : celui que git écrit pour une copie liée
# (`.git/worktrees/<nom>/commondir`), qui désigne le dossier `.git` lui-même.
_LINKED_COMMONDIR = "../.."
_COMMONDIR_MAX_BYTES = 16
# Les entrées qui font d'un dossier un dépôt aux yeux de git, sans dossier `.git`.
_REPOSITORY_ENTRIES = frozenset({"head", "objects", "refs", "commondir"})

# Réglages Git admis dans un dépôt restauré : ceux qu'écrivent `git init` et `git clone`.
# Liste fermée plutôt que liste des réglages dangereux : plusieurs font lancer une commande
# par git (`core.fsmonitor`, `core.sshCommand`, `core.hooksPath`, `remote.*.uploadpack`,
# pilotes `filter`, `diff`, `merge`, `alias`, `include`…), et une liste d'exclusion
# oublierait le prochain.
_GIT_ALLOWED: dict[str, frozenset[str]] = {
    "core": frozenset(
        {
            "repositoryformatversion",
            "filemode",
            "bare",
            "logallrefupdates",
            "symlinks",
            "ignorecase",
            "precomposeunicode",
        }
    ),
    "remote": frozenset({"url", "fetch", "pushurl", "prune", "tagopt"}),
    "branch": frozenset({"remote", "merge", "rebase"}),
    "extensions": frozenset({"objectformat", "worktreeconfig"}),
    "user": frozenset({"name", "email"}),
    "gc": frozenset({"auto", "autodetach"}),
}

ProgressFn = Callable[[str, int, int], Awaitable[None]]


class RestoreRefused(Exception):
    """Un contrôle bloquant a échoué : code d'erreur de l'API et ses paramètres."""

    def __init__(self, code: str, **args: object) -> None:
        super().__init__(code)
        self.code = code
        self.args_dict = args


# --- Chemins ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Volume:
    name: str
    root: Path
    # Sous-dossiers de la racine qui ne font pas partie du volume restauré : d'autres
    # volumes montés dedans, le dossier de restauration. Jamais déplacés.
    reserved: frozenset[str]

    @property
    def staging(self) -> Path:
        return self.root / RESTORE_DIRNAME / self.name

    @property
    def new(self) -> Path:
        return self.staging / "nouveau"

    @property
    def old(self) -> Path:
        return self.staging / "ancien"


def restore_dir(settings: Settings) -> Path:
    return settings.work_volume_path / RESTORE_DIRNAME


def snapshots_root(settings: Settings) -> Path:
    return settings.snapshots_volume_path or settings.work_volume_path / ".cliches"


def worktrees_root(settings: Settings) -> Path:
    return settings.worktrees_volume_path or settings.work_volume_path / ".worktrees"


def volumes(settings: Settings) -> list[Volume]:
    work = settings.work_volume_path
    nested = {
        p.name
        for p in (snapshots_root(settings), worktrees_root(settings), settings.sources_volume_path)
        if p.resolve().parent == work.resolve()
    }
    return [
        Volume("work", work, frozenset({RESTORE_DIRNAME, *nested})),
        Volume("snapshots", snapshots_root(settings), frozenset({RESTORE_DIRNAME})),
    ]


# --- Lecture de l'archive ---------------------------------------------------------------


def open_archive(path: Path) -> zipfile.ZipFile:
    """Le zip, ou un refus : un fichier coupé n'a pas de répertoire central (écrit à la
    fin, après le manifeste), et un fichier quelconque n'en a pas non plus."""
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError):
        raise RestoreRefused("restore_not_a_backup") from None


def read_manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        info = archive.getinfo(MANIFEST)
    except KeyError:
        # Le manifeste part en dernier : son absence est celle d'une archive coupée, ou
        # d'un zip qui n'est pas une sauvegarde.
        raise RestoreRefused("restore_not_a_backup") from None
    if info.file_size > MANIFEST_MAX_BYTES:
        raise RestoreRefused("restore_not_a_backup")
    try:
        manifest = json.loads(archive.read(MANIFEST))
    except (ValueError, zipfile.BadZipFile, OSError, EOFError, RecursionError):
        # `RecursionError` : un JSON trop imbriqué pour être lu. Un manifeste écrit par
        # Ossie n'a que quelques niveaux ; celui-là n'est pas une sauvegarde.
        raise RestoreRefused("restore_not_a_backup") from None
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != FORMAT
        or manifest.get("format_version") != FORMAT_VERSION
    ):
        raise RestoreRefused("restore_not_a_backup")
    return manifest


@dataclass
class Part:
    """Une partie de l'archive (table ou volume), telle que le manifeste l'annonce."""

    entry: str
    size: int
    sha256: str


@dataclass
class Plan:
    """Ce que la restauration fera, lu et vérifié dans le manifeste."""

    manifest: dict[str, Any]
    schema_version: int
    # Tables à charger : nom → (colonnes dans l'ordre du fichier, partie).
    tables: dict[str, tuple[list[str], Part]]
    # Toutes les tables que l'archive décrit (structure seule comprise).
    described: dict[str, list[str]]
    volumes: dict[str, Part]
    sequences: list[tuple[str, int, bool]]

    def rows(self, table: str) -> int:
        for t in self.manifest.get("tables", []):
            if isinstance(t, dict) and t.get("name") == table:
                return int(t.get("rows") or 0)
        return 0


def _part(archive: zipfile.ZipFile, entry: object, size: object, digest: object) -> Part:
    if not isinstance(entry, str) or not isinstance(size, int) or not isinstance(digest, str):
        raise RestoreRefused("restore_archive_incomplete")
    try:
        info = archive.getinfo(entry)
    except KeyError:
        raise RestoreRefused("restore_archive_incomplete") from None
    # Piège 3 : la taille décompressée est celle du répertoire central, que `zipfile`
    # n'outrepasse jamais en lecture. Elle doit être celle du manifeste, vérifiée ensuite
    # par l'empreinte.
    if info.file_size != size or size < 0:
        raise RestoreRefused("restore_archive_incomplete")
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise RestoreRefused("restore_archive_unexpected_entry", entry=entry)
    return Part(entry, size, digest)


def plan_archive(archive: zipfile.ZipFile, manifest: dict[str, Any], master_key: bytes) -> Plan:
    """Contrôles qui ne demandent que le manifeste et la liste du zip."""
    # La clé maîtresse d'abord : c'est le refus le plus probable sur une nouvelle machine,
    # et son message dit quoi faire.
    check = manifest.get("key_check")
    expected = key_check(master_key)
    value = check.get("value") if isinstance(check, dict) else None
    # `compare_digest` n'accepte que de l'ASCII : une autre valeur n'est pas une empreinte,
    # comme pour la signature (`signature_matches`).
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not hmac.compare_digest(value, expected)
    ):
        raise RestoreRefused("restore_other_master_key")
    # La signature ensuite, avant toute autre lecture du manifeste (ticket bc33ae6b) : tout
    # ce qui suit le croit, à commencer par l'empreinte de chaque partie. Sans signature
    # valable, rien ne dit que l'archive est restée celle qu'une instance a produite. Une
    # archive sans signature (faite avant ce contrôle) reçoit le même refus.
    if not signature_matches(manifest, master_key):
        raise RestoreRefused("restore_signature_invalid")

    database = manifest.get("database")
    if not isinstance(database, dict):
        raise RestoreRefused("restore_not_a_backup")
    version = database.get("schema_version")
    if not isinstance(version, int):
        raise RestoreRefused("restore_not_a_backup")
    known = [m.version for m in file_load_migrations()]
    latest = known[-1] if known else 0
    if version > latest:
        raise RestoreRefused("restore_schema_newer", archive=version, instance=latest)
    if version not in known:
        # Une version que les migrations de cette instance ne connaissent pas (autre lignée
        # du code) : sa structure ne peut pas être rejouée.
        raise RestoreRefused("restore_schema_unknown", archive=version)
    # Piège 19 : les lignes sont en UTF-8 (COPY en texte, encodage de la connexion).
    encoding = str(database.get("encoding") or "")
    if encoding.upper() not in ("UTF8", "UTF-8") or database.get("copy_format") != "text":
        raise RestoreRefused("restore_encoding", encoding=encoding)

    names = archive.namelist()
    if len(names) != len(set(names)):
        # Deux entrées du même nom : `zipfile` lirait la dernière, l'empreinte la première.
        raise RestoreRefused("restore_archive_unexpected_entry", entry=_duplicate(names))
    expected_entries = {MANIFEST}
    tables: dict[str, tuple[list[str], Part]] = {}
    described: dict[str, list[str]] = {}
    raw_tables = manifest.get("tables")
    if not isinstance(raw_tables, list):
        raise RestoreRefused("restore_not_a_backup")
    for table in raw_tables:
        if not isinstance(table, dict):
            raise RestoreRefused("restore_not_a_backup")
        name = table.get("name")
        # Piège 1 : un nom de table n'est jamais qu'un identifiant simple ; il est de plus
        # comparé aux tables que les migrations de l'instance créent (`db_restore`).
        if not isinstance(name, str) or not _TABLE_NAME.match(name) or name in described:
            raise RestoreRefused("restore_table_unexpected", table=str(name)[:80])
        raw_columns = [c.get("name") for c in table.get("columns") or [] if isinstance(c, dict)]
        columns = [c for c in raw_columns if isinstance(c, str) and c]
        if not columns or len(columns) != len(raw_columns):
            raise RestoreRefused("restore_not_a_backup")
        described[name] = columns
        if table.get("mode") == "full":
            entry = f"base/{name}.copy"
            if table.get("entry") != entry:
                raise RestoreRefused(
                    "restore_archive_unexpected_entry", entry=str(table.get("entry"))
                )
            tables[name] = (columns, _part(archive, entry, table.get("bytes"), table.get("sha256")))
            expected_entries.add(entry)
        elif table.get("mode") != "structure":
            raise RestoreRefused("restore_not_a_backup")

    parts: dict[str, Part] = {}
    raw_volumes = manifest.get("volumes")
    if not isinstance(raw_volumes, list):
        raise RestoreRefused("restore_not_a_backup")
    for volume in raw_volumes:
        name = volume.get("name") if isinstance(volume, dict) else None
        if name not in _VOLUMES or name in parts:
            raise RestoreRefused("restore_archive_unexpected_entry", entry=str(name))
        entry = f"volumes/{name}.tar"
        if volume.get("entry") != entry:
            raise RestoreRefused("restore_archive_unexpected_entry", entry=str(volume.get("entry")))
        parts[name] = _part(archive, entry, volume.get("bytes"), volume.get("sha256"))
        expected_entries.add(entry)
    if set(parts) != set(_VOLUMES):
        raise RestoreRefused("restore_archive_incomplete")
    # Piège 1 : rien d'autre que des données de tables, deux volumes et le manifeste.
    for name in names:
        if name not in expected_entries:
            raise RestoreRefused("restore_archive_unexpected_entry", entry=name[:200])

    sequences: list[tuple[str, int, bool]] = []
    for seq in manifest.get("sequences") or []:
        if not isinstance(seq, dict):
            raise RestoreRefused("restore_not_a_backup")
        name, value, called = seq.get("name"), seq.get("last_value"), seq.get("is_called")
        if not isinstance(name, str) or not _TABLE_NAME.match(name) or not isinstance(value, int):
            raise RestoreRefused("restore_not_a_backup")
        sequences.append((name, value, bool(called)))
    return Plan(manifest, version, tables, described, parts, sequences)


def _duplicate(names: list[str]) -> str:
    seen: set[str] = set()
    for name in names:
        if name in seen:
            return name[:200]
        seen.add(name)
    return ""


class _HashingReader:
    """Lecture d'une partie du zip, hachée et comptée au passage : l'empreinte se vérifie
    pendant la lecture qui sert, sans relire la partie."""

    def __init__(self, handle: IO[bytes]) -> None:
        self._handle = handle
        self.digest = hashlib.sha256()
        self.size = 0

    def read(self, n: int = -1) -> bytes:
        data = self._handle.read(n)
        self.digest.update(data)
        self.size += len(data)
        return data

    def drain(self) -> None:
        while self.read(CHUNK_BYTES):
            pass

    def matches(self, part: Part) -> bool:
        return self.size == part.size and hmac.compare_digest(self.digest.hexdigest(), part.sha256)


def verify_table_parts(
    archive: zipfile.ZipFile, plan: Plan, progress: Callable[[int], None]
) -> None:
    """Empreinte de chaque table (piège 10 du ticket 1) : une archive coupée ou altérée est
    refusée avant tout changement."""
    for _name, (_columns, part) in sorted(plan.tables.items()):
        try:
            with archive.open(part.entry) as handle:
                reader = _HashingReader(handle)
                reader.drain()
        except (zipfile.BadZipFile, OSError, EOFError):
            raise RestoreRefused("restore_archive_incomplete") from None
        if not reader.matches(part):
            raise RestoreRefused("restore_archive_incomplete")
        progress(part.size)


# --- Volumes : contrôle des chemins (pièges 1, 2, 3) ------------------------------------


@dataclass
class _TarRules:
    """Ce qu'un tar de volume peut contenir. Les mêmes règles servent au contrôle avant
    tout changement (`scan_volume`) et pendant l'extraction (`extract_volume`)."""

    volume: str
    cap: int
    total: int = 0
    seen: set[str] = field(default_factory=set)
    # Tous les dossiers parents implicites des membres vus.
    parents: set[str] = field(default_factory=set)
    links: dict[str, str] = field(default_factory=dict)
    files: set[str] = field(default_factory=set)
    dirs: set[str] = field(default_factory=set)
    configs: list[str] = field(default_factory=list)
    # Renvois `commondir` des copies liées, dont le contenu reste à lire.
    commondirs: list[str] = field(default_factory=list)
    # Par dossier d'espace ou de copie de travail : celles de ses entrées qui en feraient
    # un dépôt (`_REPOSITORY_ENTRIES`).
    repository_entries: dict[str, set[str]] = field(default_factory=dict)
    skipped: int = 0

    def admit(self, member: tarfile.TarInfo) -> str | None:
        """Le chemin normalisé du membre à extraire, None s'il est laissé de côté ; un
        membre dangereux fait refuser toute l'archive."""
        name = member.name
        if "\x00" in name or name.startswith("/"):
            raise RestoreRefused("restore_unsafe_path", entry=name[:200])
        parts = [p for p in PurePosixPath(name).parts if p not in ("", ".")]
        if any(p == ".." for p in parts):
            # Piège 2 : « zip slip ».
            raise RestoreRefused("restore_unsafe_path", entry=name[:200])
        if not parts:
            return None
        if parts[0] == RESTORE_DIRNAME:
            self.skipped += 1
            return None
        if self.volume == "work" and not _UUID.match(parts[0]):
            # La racine du volume de travail sert de HOME à git (`spaces/workdir.py`) : un
            # `.gitconfig` ou un `.config/git/config` y serait lu par toutes les commandes.
            # Seuls les dossiers d'espaces (nommés par leur identifiant) sont repris ; le
            # script d'identification (`askpass.sh`) est réécrit par l'application.
            self.skipped += 1
            return None
        norm = "/".join(parts)
        if norm in self.dirs and member.isdir():
            # `extractall` repasse les dossiers au filtre pour poser leurs droits à la fin ;
            # un dossier nommé deux fois n'écrit rien de plus.
            return norm
        if norm in self.seen:
            raise RestoreRefused("restore_unsafe_path", entry=name[:200])
        for i in range(1, len(parts)):
            if "/".join(parts[:i]) in self.links:
                # Écrire à travers un lien : la cible réelle échappe au contrôle des chemins.
                raise RestoreRefused("restore_unsafe_path", entry=name[:200])
        if member.isreg():
            self.total += member.size
            # Piège 3 : la somme des tailles des fichiers ne dépasse pas la taille du tar
            # annoncée (et vérifiée par son empreinte) ; le manifeste seul ne fait pas foi.
            if self.total > self.cap:
                raise RestoreRefused("restore_archive_incomplete")
            self.files.add(norm)
        elif member.issym():
            if norm in self.parents:
                raise RestoreRefused("restore_unsafe_path", entry=name[:200])
            self._check_link(norm, parts, member.linkname)
            self.links[norm] = member.linkname
        elif member.islnk():
            target = "/".join(p for p in PurePosixPath(member.linkname).parts if p not in ("", "."))
            if target not in self.files:
                raise RestoreRefused("restore_unsafe_path", entry=name[:200])
        elif member.isdir():
            self.dirs.add(norm)
        else:
            # Ni périphérique, ni tube : rien qu'un volume d'Ossie contienne.
            raise RestoreRefused("restore_unsafe_path", entry=name[:200])
        if self.volume == "work":
            self._check_git(norm, parts, member)
        self.seen.add(norm)
        for i in range(1, len(parts)):
            self.parents.add("/".join(parts[:i]))
        return norm

    def _check_link(self, norm: str, parts: list[str], target: str) -> None:
        # Piège 2 : un lien relatif qui reste dans le volume, sans passer par un autre lien
        # (la résolution réelle suivrait ce lien, pas le texte). Un lien absolu est refusé.
        if not target or "\x00" in target or target.startswith("/"):
            raise RestoreRefused("restore_unsafe_path", entry=norm[:200])
        stack = list(parts[:-1])
        pieces = [p for p in PurePosixPath(target).parts if p not in ("", ".")]
        for index, piece in enumerate(pieces):
            if piece == "..":
                if not stack:
                    raise RestoreRefused("restore_unsafe_path", entry=norm[:200])
                stack.pop()
                continue
            stack.append(piece)
            if index < len(pieces) - 1 and "/".join(stack) in self.links:
                raise RestoreRefused("restore_unsafe_path", entry=norm[:200])

    def finish_links(self) -> None:
        """Les liens vus avant les liens qu'ils traversent : contrôlés une fois tout vu."""
        for norm, target in self.links.items():
            self._check_link(norm, norm.split("/"), target)

    def finish_repositories(self) -> None:
        """Le dossier d'un espace ou d'une copie de travail n'est pas lui-même un dépôt :
        contrôlé une fois tout vu. Lancé dans une copie dont le dossier `.git` ne convient
        pas, git prendrait ce dossier pour dépôt, avec des réglages et des crochets que
        `_check_git` n'a pas examinés."""
        for path, entries in self.repository_entries.items():
            if "head" in entries and ("commondir" in entries or {"objects", "refs"} <= entries):
                raise RestoreRefused("restore_git_config", entry=path[:200])

    def content_check(self, norm: str) -> Callable[[str, str], None] | None:
        """Le contrôle que demande le contenu du membre qui vient d'être admis, None s'il
        n'en demande pas."""
        if self.configs[-1:] == [norm]:
            return check_git_config
        if self.commondirs[-1:] == [norm]:
            return check_commondir
        return None

    def _check_git(self, norm: str, parts: list[str], member: tarfile.TarInfo) -> None:
        # Le chemin tel qu'il est écrit, puis tel que le lit un système de fichiers qui
        # ignore la casse et les points finaux : `.GIT`, `.git.` ou `HOOKS` y désignent
        # `.git` et `hooks` (ticket b99d19b7).
        read = [_as_read(p) for p in parts]
        for path in dict.fromkeys((norm, "/".join(read))):
            self._check_git_path(path, norm, member)
        if ".git" in read[:-1]:
            if member.issym():
                # Aucun lien symbolique sous un dossier `.git` : git le suivrait pour lire
                # ses réglages et ses crochets hors de ce que ces contrôles examinent.
                # Git n'en écrit aucun.
                raise RestoreRefused("restore_git_config", entry=norm[:200])
            if read[-1] == "commondir":
                self._check_commondir(norm, read, member)
        elif (
            len(parts) in (2, 3)
            and read[-1] in _REPOSITORY_ENTRIES
            # `HEAD` et `commondir` sont des fichiers : un dossier de ce nom, la copie d'une
            # branche par exemple, ne fait pas un dépôt.
            and not (member.isdir() and read[-1] in ("head", "commondir"))
        ):
            self.repository_entries.setdefault("/".join(parts[:-1]), set()).add(read[-1])

    def _check_git_path(self, path: str, norm: str, member: tarfile.TarInfo) -> None:
        last = path.rsplit("/", 1)[-1]
        if last == ".git" and not member.isdir():
            # Un fichier `.git` renvoie le dépôt ailleurs (`gitdir: …`) : les copies liées ne
            # sont pas sauvegardées, un tel fichier n'a rien à faire là.
            raise RestoreRefused("restore_git_config", entry=norm[:200])
        if _HOOK.search(path) and not member.isdir() and not last.endswith(".sample"):
            raise RestoreRefused("restore_git_config", entry=norm[:200])
        if _GIT_CONFIG.search(path):
            if not member.isreg() or member.size > GIT_CONFIG_MAX_BYTES:
                raise RestoreRefused("restore_git_config", entry=norm[:200])
            if self.configs[-1:] != [norm]:
                self.configs.append(norm)

    def _check_commondir(self, norm: str, read: list[str], member: tarfile.TarInfo) -> None:
        # Un fichier `commondir` fait lire à git ses réglages et ses crochets dans le
        # dossier qu'il désigne, que ces contrôles n'examinent pas. À la racine d'un dossier
        # `.git`, git n'en écrit jamais : refusé. Pour une copie liée
        # (`.git/worktrees/<nom>/`), git écrit toujours le même renvoi, vers le dossier
        # `.git` lui-même, et une sauvegarde le porte pour chaque vue de brouillon : seul
        # ce contenu est admis (`check_commondir`).
        if read[-2] == ".git":
            raise RestoreRefused("restore_git_config", entry=norm[:200])
        if read[-4:-2] == [".git", "worktrees"]:
            if not member.isreg() or member.size > _COMMONDIR_MAX_BYTES:
                raise RestoreRefused("restore_git_config", entry=norm[:200])
            self.commondirs.append(norm)


def _as_read(name: str) -> str:
    """Le segment tel que le lit un système de fichiers qui ignore la casse et les points
    ou espaces finaux : même règle que `is_git_dir_name`, étendue aux autres noms."""
    return ".git" if is_git_dir_name(name) else name.rstrip(". ").lower()


def check_commondir(text: str, entry: str) -> None:
    """Refuse le renvoi `commondir` d'une copie liée qui ne désigne pas le dossier `.git`
    lui-même (`_LINKED_COMMONDIR`, ce que git écrit)."""
    if text.rstrip("\r\n") != _LINKED_COMMONDIR:
        raise RestoreRefused("restore_git_config", entry=entry[:200])


def check_git_config(text: str, entry: str) -> None:
    """Refuse un réglage Git hors de la liste admise (`_GIT_ALLOWED`)."""
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            header = line[1:].split("]", 1)[0].strip()
            # `[remote "origin"]`, ou l'ancienne forme `[remote.origin]`.
            section = header.split(None, 1)[0].split(".", 1)[0].strip('"').lower()
            if section not in _GIT_ALLOWED:
                raise RestoreRefused("restore_git_config", entry=entry[:200])
            rest = line.split("]", 1)[1].strip() if "]" in line else ""
            if not rest or rest[0] in "#;":
                continue
            line = rest
        key = re.split(r"[\s=]", line, maxsplit=1)[0].lower()
        if not section or key not in _GIT_ALLOWED[section]:
            raise RestoreRefused("restore_git_config", entry=entry[:200])
        if section == "remote" and key in _REMOTE_ADDRESS_KEYS:
            _check_remote_address(line, entry)


# Les clés d'un dépôt distant qui portent son adresse.
_REMOTE_ADDRESS_KEYS = frozenset({"url", "pushurl"})
_REMOTE_ADDRESS = re.compile(r"https?://", re.IGNORECASE)


def _check_remote_address(line: str, entry: str) -> None:
    """Refuse une adresse de dépôt distant qui n'est pas en http(s) (ticket A6-bis).

    Ossie ne clone une copie de travail que depuis l'adresse d'un espace, toujours en
    http(s) (`validate_space`). Toute autre adresse ferait parler git à un autre dépôt que
    la forge, un dossier du serveur par exemple. Le début de la valeur suffit : git lit la
    valeur depuis le premier caractère après `=`, un guillemet ouvrant mis à part, et une
    valeur qui commence par `http://` ou `https://` reste une adresse de ce protocole."""
    _key, sep, value = line.partition("=")
    value = value.strip()
    if value.startswith('"'):
        value = value[1:]
    if not sep or not _REMOTE_ADDRESS.match(value):
        raise RestoreRefused("restore_git_config", entry=entry[:200])


def scan_volume(archive: zipfile.ZipFile, name: str, part: Part) -> _TarRules:
    """Lit tout le tar du volume sans rien écrire : chemins, liens, dépôts Git, tailles, et
    son empreinte."""
    rules = _TarRules(name, part.size)
    try:
        with archive.open(part.entry) as handle:
            reader = _HashingReader(handle)
            with tarfile.open(fileobj=reader, mode="r|") as tar:  # type: ignore[call-overload]
                for member in tar:
                    norm = rules.admit(member)
                    check = rules.content_check(norm) if norm is not None else None
                    if norm is not None and check is not None:
                        data = tar.extractfile(member)
                        text = data.read(GIT_CONFIG_MAX_BYTES + 1) if data else b""
                        check(text.decode("utf-8", "replace"), norm)
            # Le bourrage de fin du tar compte dans l'empreinte.
            reader.drain()
    except (tarfile.TarError, zipfile.BadZipFile, OSError, EOFError):
        raise RestoreRefused("restore_archive_incomplete") from None
    if not reader.matches(part):
        raise RestoreRefused("restore_archive_incomplete")
    rules.finish_links()
    rules.finish_repositories()
    return rules


def extract_volume(archive: zipfile.ZipFile, name: str, part: Part, dest: Path) -> int:
    """Extrait le tar du volume dans `dest` (vide). Mêmes règles qu'au contrôle, plus le
    filtre `data` de `tarfile` en seconde garde (chemins résolus sur le disque, bits
    setuid retirés, propriétaire non repris). Rend le nombre de fichiers extraits.

    Piège 18 : les fichiers appartiennent à l'utilisateur du processus (aucun `chown`), et
    gardent leurs droits (le bit exécutable d'un fichier suivi par Git, par exemple)."""
    rules = _TarRules(name, part.size)

    def admit(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
        if rules.admit(member) is None:
            return None
        return tarfile.data_filter(member, path)

    dest.mkdir(parents=True, exist_ok=False)
    try:
        with archive.open(part.entry) as handle:
            reader = _HashingReader(handle)
            with tarfile.open(fileobj=reader, mode="r|") as tar:  # type: ignore[call-overload]
                # Chaque membre passe par `admit` (règles du volume + filtre `data`).
                tar.extractall(dest, filter=admit)  # noqa: S202
            reader.drain()
    except (tarfile.TarError, zipfile.BadZipFile, EOFError):
        raise RestoreRefused("restore_archive_incomplete") from None
    if not reader.matches(part):
        raise RestoreRefused("restore_archive_incomplete")
    rules.finish_links()
    rules.finish_repositories()
    # Les réglages Git et les renvois `commondir` relus sur le disque : le filtre de
    # `tarfile` ne voit pas le contenu.
    for entries, limit, check in (
        (rules.configs, GIT_CONFIG_MAX_BYTES, check_git_config),
        (rules.commondirs, _COMMONDIR_MAX_BYTES, check_commondir),
    ):
        for entry in entries:
            path = dest / entry
            if path.is_symlink() or path.stat().st_size > limit:
                raise RestoreRefused("restore_git_config", entry=entry[:200])
            check(path.read_text("utf-8", "replace"), entry)
    return len(rules.files)


# --- Place sur le disque (pièges 3 et 8) ------------------------------------------------


def disk_needs(plan: Plan, vols: list[Volume]) -> dict[int, tuple[Path, int]]:
    """Par système de fichiers : ce que l'extraction écrira. L'ancien contenu reste en
    place jusqu'à la fin (deux fois la place, piège 8) : seul le nouveau est à trouver."""
    needs: dict[int, tuple[Path, int]] = {}
    for volume in vols:
        # Un volume pas encore créé (clichés jamais pris) : son parent porte la place.
        where = volume.root if volume.root.exists() else volume.root.parent
        device = where.stat().st_dev
        path, total = needs.get(device, (where, 0))
        needs[device] = (path, total + plan.volumes[volume.name].size)
    return needs


def check_disk(plan: Plan, vols: list[Volume]) -> None:
    for path, needed in disk_needs(plan, vols).values():
        free = shutil.disk_usage(path).free
        if needed + DISK_MARGIN_BYTES > free:
            raise RestoreRefused(
                "restore_disk_space", needed=needed + DISK_MARGIN_BYTES, free=free, path=str(path)
            )


# --- Base : contrôles sur des tables temporaires ----------------------------------------


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


async def _copy_part(
    conn: asyncpg.Connection,
    archive: zipfile.ZipFile,
    part: Part,
    table: str,
    columns: list[str],
) -> None:
    """Charge une partie dans `table` par `COPY FROM`, et vérifie son empreinte au passage
    (le fichier a pu changer depuis le contrôle) : un écart fait échouer la transaction."""
    handle = await asyncio.to_thread(archive.open, part.entry)
    reader = _HashingReader(handle)

    async def chunks() -> AsyncIterator[bytes]:
        while True:
            data = await asyncio.to_thread(reader.read, CHUNK_BYTES)
            if not data:
                return
            yield data

    try:
        await conn.copy_to_table(table, source=chunks(), columns=columns, format="text")
    finally:
        handle.close()
    if not reader.matches(part):
        raise RestoreRefused("restore_archive_incomplete")


@dataclass
class Summary:
    """Ce que la fenêtre de confirmation montre."""

    created_at: str
    ossie_version: str
    schema_version: int
    instance_schema_version: int
    users: int
    spaces: int
    archive_bytes: int
    your_account_present: bool
    your_account_admin: bool
    public_url: str

    def payload(self) -> dict[str, object]:
        return dict(self.__dict__)


_ADMIN_TABLES = ("users", "profiles", "teams", "user_teams", "schema_migrations")


async def db_inspect(
    conn: asyncpg.Connection,
    archive: zipfile.ZipFile,
    plan: Plan,
    current: User | None,
    archive_bytes: int,
) -> Summary:
    """Contrôles qui lisent des lignes : un compte qui peut encore administrer, des
    migrations jouées qui sont celles de cette instance, et votre compte.

    Les lignes sont chargées dans des tables TEMPORAIRES, toutes les colonnes en `text` :
    aucun type ni nom venu de l'archive n'entre dans le SQL sans être cité, et rien de
    l'instance ne change (une table temporaire disparaît avec la connexion)."""
    encoding = await conn.fetchval("SHOW server_encoding")
    if str(encoding).upper() != "UTF8":
        raise RestoreRefused("restore_encoding", encoding=str(encoding))
    latest = file_load_migrations()[-1].version
    if plan.schema_version == latest:
        # Piège 1, au plus tôt : à version égale, les tables de l'archive sont celles de
        # cette instance. Une archive plus ancienne est vérifiée contre le schéma rejoué,
        # dans la transaction de la restauration (`db_restore`).
        _check_described(
            plan, {t.name: {c.name for c in t.columns} for t in await db_list_tables(conn)}
        )
    async with conn.transaction():
        present: dict[str, set[str]] = {}
        for name in _ADMIN_TABLES:
            if name not in plan.tables:
                continue
            columns, part = plan.tables[name]
            temp = f"restauration_{name}"
            await conn.execute(
                f"CREATE TEMP TABLE {_ident(temp)} ("
                + ", ".join(f"{_ident(c)} text" for c in columns)
                + ") ON COMMIT DROP"
            )
            try:
                await _copy_part(conn, archive, part, temp, columns)
            except asyncpg.PostgresError:
                raise RestoreRefused("restore_archive_incomplete") from None
            present[name] = set(columns)
        _check_migrations_rows(await _rows(conn, present, "schema_migrations"), plan)
        admins = await _db_admin_ids(conn, present)
        if not admins:
            raise RestoreRefused("restore_no_admin")
        yours = False
        if current is not None and "users" in present and {"id", "email"} <= present["users"]:
            yours = bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM restauration_users "
                    "WHERE id = $1 OR lower(email) = lower($2))",
                    str(current.id),
                    current.email,
                )
            )
        your_admin = False
        if current is not None and yours:
            your_admin = bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM restauration_users "
                    "WHERE (id = $1 OR lower(email) = lower($2)) AND id = ANY($3::text[]))",
                    str(current.id),
                    current.email,
                    sorted(admins),
                )
            )
    ossie = plan.manifest.get("ossie")
    return Summary(
        created_at=str(plan.manifest.get("created_at") or ""),
        ossie_version=str(ossie.get("version") or "") if isinstance(ossie, dict) else "",
        schema_version=plan.schema_version,
        instance_schema_version=file_load_migrations()[-1].version,
        users=plan.rows("users"),
        spaces=plan.rows("git_spaces"),
        archive_bytes=archive_bytes,
        your_account_present=yours,
        your_account_admin=your_admin,
        public_url=_public_url(plan.manifest),
    )


def _public_url(manifest: dict[str, Any]) -> str:
    review = manifest.get("to_review_after_restore")
    return str(review.get("public_url") or "") if isinstance(review, dict) else ""


async def _rows(
    conn: asyncpg.Connection, present: dict[str, set[str]], name: str
) -> list[asyncpg.Record]:
    if name not in present:
        return []
    rows: list[asyncpg.Record] = await conn.fetch(
        f"SELECT * FROM {_ident('restauration_' + name)}"  # noqa: S608 — identifiant cité
    )
    return rows


def _check_migrations_rows(rows: list[asyncpg.Record], plan: Plan) -> None:
    """Les migrations jouées dans l'archive sont, une à une, celles de cette instance
    jusqu'à sa version : sinon la structure rejouée ne serait pas celle des lignes."""
    mine = {m.version: m for m in file_load_migrations() if m.version <= plan.schema_version}
    theirs: dict[int, str] = {}
    for row in rows:
        try:
            theirs[int(row["version"])] = str(row["fingerprint"])
        except (KeyError, TypeError, ValueError):
            raise RestoreRefused("restore_schema_unknown", archive=plan.schema_version) from None
    if set(theirs) != set(mine):
        raise RestoreRefused("restore_schema_unknown", archive=plan.schema_version)
    for version, fingerprint in theirs.items():
        migration = mine[version]
        if fingerprint != migration.fingerprint and fingerprint not in REWORDED.get(
            migration.name, ()
        ):
            raise RestoreRefused("restore_schema_unknown", archive=plan.schema_version)


async def _db_admin_ids(conn: asyncpg.Connection, present: dict[str, set[str]]) -> set[str]:
    """Les comptes de l'archive qui tiendront `backup:admin` : profil personnel ou profil
    d'une équipe, administrateur ou portant la capacité (même règle que
    `profiles.service._global_capabilities`)."""
    users, profiles = present.get("users", set()), present.get("profiles", set())
    if not {"id", "profile_id"} <= users or not {"id", "is_admin", "capabilities"} <= profiles:
        return set()
    grants = "(p.is_admin = 't' OR 'backup:admin' = ANY (p.capabilities::text[]))"
    clauses = [
        "EXISTS (SELECT 1 FROM restauration_profiles p WHERE p.id = u.profile_id AND "  # noqa: S608
        + grants
        + ")"
    ]
    teams, members = present.get("teams", set()), present.get("user_teams", set())
    if {"id", "profile_id"} <= teams and {"user_id", "team_id"} <= members:
        clauses.append(
            "EXISTS (SELECT 1 FROM restauration_user_teams ut "  # noqa: S608
            "JOIN restauration_teams t ON t.id = ut.team_id "
            "JOIN restauration_profiles p ON p.id = t.profile_id "
            "WHERE ut.user_id = u.id AND " + grants + ")"
        )
    try:
        rows = await conn.fetch(
            f"SELECT u.id FROM restauration_users u WHERE {' OR '.join(clauses)}"  # noqa: S608
        )
    except asyncpg.DataError:
        # Un tableau de capacités illisible : aucun administrateur prouvé.
        return set()
    return {str(r["id"]) for r in rows}


# --- Base : la restauration, en une transaction -----------------------------------------


@dataclass
class DbResult:
    tables: int
    rows: int


async def _db_drop_application_objects(conn: asyncpg.Connection) -> None:
    """Supprime les objets du schéma de l'application, hors extensions : la structure est
    ensuite rejouée par les migrations. Noms lus dans le catalogue et cités par le serveur
    (`format('%I')`), jamais venus de l'archive."""
    statements = [
        # Tables (les partitions et séquences possédées partent avec leur table).
        """SELECT format('DROP TABLE IF EXISTS %I CASCADE', c.relname) FROM pg_class c
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p', 'f')
             AND NOT c.relispartition
             AND NOT EXISTS (SELECT 1 FROM pg_depend d
                             WHERE d.objid = c.oid AND d.deptype = 'e')""",
        """SELECT format('DROP VIEW IF EXISTS %I CASCADE', c.relname) FROM pg_class c
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = current_schema() AND c.relkind = 'v'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d
                             WHERE d.objid = c.oid AND d.deptype = 'e')""",
        """SELECT format('DROP MATERIALIZED VIEW IF EXISTS %I CASCADE', c.relname) FROM pg_class c
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = current_schema() AND c.relkind = 'm'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d
                             WHERE d.objid = c.oid AND d.deptype = 'e')""",
        """SELECT format('DROP SEQUENCE IF EXISTS %I CASCADE', c.relname) FROM pg_class c
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = current_schema() AND c.relkind = 'S'
             AND NOT EXISTS (SELECT 1 FROM pg_depend d
                             WHERE d.objid = c.oid AND d.deptype = 'e')""",
        """SELECT format('DROP ROUTINE IF EXISTS %s CASCADE', p.oid::regprocedure) FROM pg_proc p
           JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = current_schema() AND p.prokind IN ('f', 'p')
             AND NOT EXISTS (SELECT 1 FROM pg_depend d
                             WHERE d.objid = p.oid AND d.deptype = 'e')""",
        """SELECT format('DROP TYPE IF EXISTS %s CASCADE', t.oid::regtype) FROM pg_type t
           JOIN pg_namespace n ON n.oid = t.typnamespace
           WHERE n.nspname = current_schema()
             AND (t.typtype IN ('e', 'd', 'r', 'm')
                  OR (t.typtype = 'c'
                      AND (SELECT relkind FROM pg_class WHERE oid = t.typrelid) = 'c'))
             AND NOT EXISTS (SELECT 1 FROM pg_depend d
                             WHERE d.objid = t.oid AND d.deptype = 'e')""",
    ]
    for query in statements:
        for row in await conn.fetch(query):
            await conn.execute(row[0])


async def _db_foreign_keys(conn: asyncpg.Connection) -> list[tuple[str, str]]:
    """Les clés étrangères du schéma : (suppression, recréation), du catalogue."""
    rows = await conn.fetch(
        """
        SELECT format('ALTER TABLE %I DROP CONSTRAINT %I', c.relname, k.conname) AS drop,
               format('ALTER TABLE %I ADD CONSTRAINT %I %s', c.relname, k.conname,
                      pg_get_constraintdef(k.oid)) AS add
        FROM pg_constraint k
        JOIN pg_class c ON c.oid = k.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE k.contype = 'f' AND n.nspname = current_schema()
        ORDER BY c.relname, k.conname
        """
    )
    return [(r["drop"], r["add"]) for r in rows]


async def db_restore(
    conn: asyncpg.Connection,
    archive: zipfile.ZipFile,
    plan: Plan,
    actor: User | None,
    restore_id: str,
    progress: ProgressFn,
    *,
    migrations: list[Migration] | None = None,
    after_load: Callable[[], Awaitable[None]] | None = None,
) -> DbResult:
    """Remplace la base, en une transaction (voir le module). `after_load` : point
    d'arrêt des tests, pour provoquer un échec au milieu (piège 8)."""
    migrations = migrations if migrations is not None else file_load_migrations()
    loaded = rows = 0
    async with conn.transaction():
        # Une connexion oubliée qui tiendrait une table ne bloque pas la restauration sans
        # fin : elle échoue, et la transaction annulée laisse la base d'avant.
        await conn.execute("SET LOCAL lock_timeout = '30s'")
        await _db_drop_application_objects(conn)
        await db_ensure_tracking_table(conn)
        for migration in migrations:
            if migration.version <= plan.schema_version:
                await db_apply_migration(conn, migration)
        # Piège 1 : les tables attendues sont celles que les migrations de CETTE instance
        # viennent de créer ; l'archive ne nomme qu'un sous-ensemble connu.
        _check_described(
            plan, {t.name: {c.name for c in t.columns} for t in await db_list_tables(conn)}
        )
        # Les clés étrangères sont retirées le temps du chargement, puis remises : leur
        # recréation vérifie toutes les lignes, quel que soit l'ordre des tables (des
        # références croisées n'ont pas d'ordre de chargement).
        foreign_keys = await _db_foreign_keys(conn)
        for drop, _add in foreign_keys:
            await conn.execute(drop)
        # Les lignes posées par les migrations (profils, réglages par défaut…) cèdent la
        # place à celles de l'archive, qui les contient telles que l'instance les avait.
        # Noms vérifiés contre le catalogue juste avant (`_check_described`).
        seeded = sorted(n for n in plan.described if n != "schema_migrations")
        if seeded:
            await conn.execute("TRUNCATE " + ", ".join(_ident(n) for n in seeded))
        # `schema_migrations` vient du rejeu ci-dessus (vérifiée égale à celle de
        # l'archive au contrôle) : ses lignes d'archive ne sont pas rechargées.
        todo = sorted(n for n in plan.tables if n != "schema_migrations")
        for index, name in enumerate(todo):
            columns, part = plan.tables[name]
            await progress("database", index, len(todo))
            await _copy_part(conn, archive, part, name, columns)
            loaded += 1
            rows += plan.rows(name)
        if after_load is not None:
            await after_load()
        for _drop, add in foreign_keys:
            await conn.execute(add)
        # Piège 20 : les séquences reprennent leur valeur ; seules celles du schéma rejoué.
        known = {
            r["relname"]
            for r in await conn.fetch(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relkind = 'S' AND n.nspname = current_schema()"
            )
        }
        for name, value, called in plan.sequences:
            if name not in known:
                raise RestoreRefused("restore_table_unexpected", table=name)
            await conn.execute(
                "SELECT setval(format('%I', $1::text)::regclass, $2, $3)", name, value, called
            )
        # Piège 10 : une archive plus ancienne reçoit les migrations suivantes, par le même
        # chemin que le démarrage.
        for migration in migrations:
            if migration.version > plan.schema_version:
                await db_apply_migration(conn, migration)
        await progress("database", len(todo), len(todo))
        # Piège 12 : les sessions sont des cookies signés, pas des lignes ; un cookie émis
        # avant la restauration et qui nomme un compte de l'archive vaudrait avec les droits
        # de l'archive. Tous les comptes refusent désormais une session plus ancienne.
        await conn.execute("UPDATE users SET sessions_valid_after = clock_timestamp()")
        # Piège 22 : la ligne d'audit est écrite dans la base restaurée, dans la même
        # transaction. Elle sert aussi de preuve de bascule à la reprise (piège 9).
        created = plan.manifest.get("created_at")
        await record(
            conn,
            actor,
            AuditEntry(
                action=CREATED,
                object_type=AUDIT_OBJECT_TYPE,
                object_id=restore_id,
                object_label=str(created or ""),
                detail={
                    "archive_created_at": str(created or ""),
                    "archive_schema_version": plan.schema_version,
                    "tables": loaded,
                },
            ),
        )
    return DbResult(loaded, rows)


def _check_described(plan: Plan, expected: dict[str, set[str]]) -> None:
    """Les tables de l'archive sont exactement celles du schéma, colonne pour colonne."""
    for name, columns in plan.described.items():
        if name not in expected:
            raise RestoreRefused("restore_table_unexpected", table=name)
        if set(columns) != expected[name]:
            raise RestoreRefused("restore_schema_unknown", archive=plan.schema_version)
    if set(expected) - set(plan.described):
        raise RestoreRefused("restore_archive_incomplete")


async def db_restore_committed(conn: asyncpg.Connection, restore_id: str) -> bool:
    """La base a-t-elle basculé ? Sa ligne d'audit n'existe que dans la base restaurée."""
    return bool(
        await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM audit_log WHERE object_type = $1 AND object_id = $2)",
            AUDIT_OBJECT_TYPE,
            restore_id,
        )
    )


# --- Fichier témoin et échange des volumes (pièges 8 et 9) ------------------------------


def marker_path(settings: Settings) -> Path:
    return restore_dir(settings) / "en-cours"


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Écrit d'un geste (fichier à côté puis renommé) : un arrêt brutal laisse l'ancien
    contenu ou le nouveau, jamais un fichier coupé."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with tmp.open("rb") as handle:
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def swap_volume(volume: Volume, marker: dict[str, Any], save: Callable[[], None]) -> None:
    """Échange les sous-dossiers du volume : les anciens partent dans `ancien`, les
    nouveaux prennent leur place. Chaque moitié se reprend là où elle s'est arrêtée : le
    témoin dit laquelle est en cours."""
    halves: dict[str, str] = marker.setdefault("swap", {})
    if halves.get(volume.name) == "done":
        return
    volume.old.mkdir(parents=True, exist_ok=True)
    if halves.get(volume.name) != "new":
        halves[volume.name] = "old"
        save()
        for child in sorted(volume.root.iterdir()):
            if child.name not in volume.reserved:
                os.rename(child, volume.old / child.name)
        halves[volume.name] = "new"
        save()
    if volume.new.is_dir():
        for child in sorted(volume.new.iterdir()):
            os.rename(child, volume.root / child.name)
    halves[volume.name] = "done"
    save()


def discard_staging(volume: Volume) -> None:
    """Jette l'extraction d'un volume, et les dossiers créés pour elle : une restauration
    refusée ou annulée ne laisse rien, pas même un dossier de clichés vide."""
    remove_tree(volume.staging)
    for path in (volume.staging.parent, volume.root):
        with contextlib.suppress(OSError):
            path.rmdir()  # seulement s'il est vide


def remove_tree(path: Path) -> None:
    """Supprime un dossier, droits en lecture seule compris (objets Git)."""

    def writable(func: Callable[..., Any], target: str, _exc: BaseException) -> None:
        with contextlib.suppress(OSError):
            os.chmod(os.path.dirname(target), stat.S_IRWXU)
            os.chmod(target, stat.S_IRWXU)
        with contextlib.suppress(OSError):
            func(target)

    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.exists():
        shutil.rmtree(path, onexc=writable)


def empty_dir(path: Path, keep: Iterable[str] = ()) -> int:
    """Vide un dossier (pas lui-même : c'est peut-être un point de montage)."""
    kept = set(keep)
    removed = 0
    if not path.is_dir():
        return 0
    for child in path.iterdir():
        if child.name not in kept:
            remove_tree(child)
            removed += 1
    return removed


def git_repositories(work: Path) -> list[Path]:
    """Les dépôts des espaces : `<espace>/<branche>/.git`."""
    found: list[Path] = []
    for space in sorted(work.iterdir()) if work.is_dir() else []:
        if not _UUID.match(space.name) or not space.is_dir() or space.is_symlink():
            continue
        for repo in sorted(space.iterdir()):
            if (repo / ".git").is_dir() and not repo.is_symlink():
                found.append(repo)
    return found


def new_restore_id() -> str:
    return str(uuid.uuid4())
