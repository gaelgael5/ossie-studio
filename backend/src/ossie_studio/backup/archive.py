"""L'archive de sauvegarde d'une instance (epic 83f763af, ticket 4bd30611).

Contenu du zip, dans cet ordre :

- `base/<table>.copy` : les lignes de chaque table sauvegardée, au format texte de
  `COPY … TO STDOUT`, colonnes dans l'ordre noté au manifeste ;
- `volumes/work.tar`, `volumes/snapshots.tar` : les volumes, en tar ;
- `manifeste.json`, écrit EN DERNIER, et signé (`manifest_signature`).

**Export applicatif plutôt que `pg_dump`** (pièges 3, 4 et 15, et piège 1 du ticket 2) :
- l'image n'a pas de client PostgreSQL, celui de Debian bookworm est en 15 et refuse un
  serveur 16, et une base externe peut être plus récente encore ; COPY se lit avec la
  connexion de l'application, quelle que soit la version du serveur ;
- la restauration ne doit exécuter aucun SQL venu de l'archive : ici l'archive ne porte
  que des DONNÉES de tables. La structure (types, fonctions, déclencheurs, index,
  contraintes, valeurs par défaut, extensions) vient des migrations de l'instance qui
  restaure, rejouées jusqu'à `database.schema_version` du manifeste, puis les données
  sont chargées, les séquences remises à leur valeur (`sequences`), et les migrations
  suivantes appliquées. `schema_migrations` est sauvegardée comme une table ordinaire ;
- aucun propriétaire ni privilège n'est écrit : la restauration se fait sous le rôle de
  la configuration (base externe).

**Cohérence entre la base et les volumes** (piège 5). La base est lue d'abord, dans une
transaction en instantané ; les volumes sont copiés ensuite, un espace à la fois, git
suspendu sur cet espace (`gate.py`). La base cite Git (commit de base d'un brouillon,
têtes publiées, versions) et Git ne cite jamais la base : tout commit nommé par
l'instantané existait déjà quand l'espace est copié, puisqu'un dépôt ne perd pas un
objet entre deux commandes (le ramassage, `gc`, est une commande suspendue comme les
autres). L'ordre inverse laisserait la base citer un commit fait après la copie. Un
dépôt en avance sur la base (publication faite entre les deux lectures) est l'état
qu'un arrêt brutal produit déjà : le brouillon y montre des objets égaux au publié.

**Flux** (pièges 10 et 12) : rien n'est gardé en mémoire ni écrit sur le disque du
serveur. Le zip est écrit dans des fils (compression, lecture des fichiers), vers une
file bornée que la réponse HTTP vide ; un client qui ne lit plus arrête la sauvegarde au
bout de `STALL_SECONDS`, verrou et pause de git rendus. Une erreur au milieu coupe la
connexion sans écrire le manifeste : l'archive tronquée se reconnaît à la restauration.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import hashlib
import hmac
import io
import json
import os
import stat
import tarfile
import time
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

import asyncpg
import structlog

from ossie_studio.backup.gate import GitBusyError, git_gate
from ossie_studio.backup.tables import (
    STRUCTURE_ONLY,
    SequenceValue,
    Table,
    db_list_tables,
    db_sequences,
)
from ossie_studio.config import Settings

log = structlog.get_logger(__name__)

FORMAT = "ossie-sauvegarde"
FORMAT_VERSION = 1
MANIFEST = "manifeste.json"

# Verrou consultatif PostgreSQL des sauvegardes (pièges 13 et 14) : partagé par tous les
# processus du backend, et rendu par le serveur si le processus meurt (connexion fermée).
# Valeur fixe, propre à cet usage.
BACKUP_LOCK_KEY = 0x0551E_BAC_0001

# Dossier d'une restauration, à la racine de chaque volume restauré (ticket 2f779193) :
# l'archive envoyée, l'extraction à échanger et le fichier témoin. Jamais sauvegardé, jamais
# remplacé par une restauration.
RESTORE_DIRNAME = ".restauration"

# Empreinte de la clé maîtresse (piège 9) : un HMAC de cette valeur fixe avec la clé.
# Jamais la clé, un morceau ou un hachage direct de la clé : le ticket 2 compare deux
# empreintes sans rien apprendre de la clé.
KEY_CHECK_LABEL = b"ossie-studio/sauvegarde/verification-cle-maitresse/v1"

# Signature du manifeste (ticket bc33ae6b) : un HMAC, avec la clé maîtresse, de ce libellé
# suivi du manifeste entier. Le manifeste porte la taille et l'empreinte de chaque partie :
# signé, il engage tout le contenu de l'archive, et la restauration refuse une archive qui
# n'est plus celle qu'une instance tenant cette clé a produite. Libellé distinct de
# `KEY_CHECK_LABEL`, dont le HMAC est publié dans chaque manifeste : connaître l'un
# n'apprend rien de l'autre.
SIGNATURE_LABEL = b"ossie-studio/sauvegarde/signature-manifeste/v1"
SIGNATURE_FIELD = "signature"

# Attente des commandes git qui tournent sur un espace avant de le copier.
GIT_WAIT_SECONDS = 120.0
# Un client qui ne prend plus d'octets pendant ce temps arrête la sauvegarde.
STALL_SECONDS = 300.0
# Taille des morceaux remis à la réponse, et nombre de morceaux en attente : la mémoire
# tenue par une sauvegarde est bornée par leur produit.
CHUNK_BYTES = 1024 * 1024
QUEUE_CHUNKS = 8


class BackupBusyError(Exception):
    """Une sauvegarde tourne déjà (verrou consultatif tenu)."""


def key_check(master_key: bytes) -> str:
    return hmac.new(master_key, KEY_CHECK_LABEL, hashlib.sha256).hexdigest()


def manifest_signature(manifest: dict[str, Any], master_key: bytes) -> str:
    """La signature du manifeste : HMAC-SHA256, avec la clé maîtresse, de `SIGNATURE_LABEL`
    puis du manifeste sous une forme unique (tout sauf le champ `signature`, clés triées,
    sans espace, en ASCII).

    La forme est recalculée depuis le manifeste LU, pas depuis les octets du fichier : ce
    qui est vérifié est exactement ce que la restauration utilise ensuite, quelle que soit
    la mise en page du fichier."""
    body = {name: value for name, value in manifest.items() if name != SIGNATURE_FIELD}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    message = SIGNATURE_LABEL + b"\n" + canonical.encode("ascii")
    return hmac.new(master_key, message, hashlib.sha256).hexdigest()


def signature_matches(manifest: dict[str, Any], master_key: bytes) -> bool:
    """Le manifeste porte-t-il la signature que donne cette clé maîtresse ? Faux aussi
    quand la signature manque ou n'a pas la forme attendue. Comparaison à temps constant."""
    signature = manifest.get(SIGNATURE_FIELD)
    value = signature.get("value") if isinstance(signature, dict) else None
    # `compare_digest` n'accepte que de l'ASCII : une autre valeur n'est pas une signature.
    if not isinstance(value, str) or not value.isascii():
        return False
    return hmac.compare_digest(value, manifest_signature(manifest, master_key))


def signed_manifest(manifest: dict[str, Any], master_key: bytes) -> bytes:
    """Les octets du manifeste à écrire dans l'archive, signature posée."""
    manifest[SIGNATURE_FIELD] = {
        "algorithm": "HMAC-SHA256",
        "label": SIGNATURE_LABEL.decode("ascii"),
        "value": manifest_signature(manifest, master_key),
    }
    data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    # Relu comme la restauration le lira : une sauvegarde dont la signature ne se vérifierait
    # pas doit échouer maintenant, pas le jour où il faut la restaurer.
    if not signature_matches(json.loads(data), master_key):
        log.error("backup_signature_unverifiable")
        raise RuntimeError("backup_signature_unverifiable")
    return data


def archive_filename(at: datetime) -> str:
    return f"ossie-sauvegarde-{at.strftime('%Y-%m-%d-%H%M')}.zip"


def _ident(name: str) -> str:
    # Noms lus dans le catalogue de la base, jamais saisis : cités pour les majuscules.
    return '"' + name.replace('"', '""') + '"'


def _ossie_version() -> str:
    try:
        return metadata.version("ossie-studio")
    except metadata.PackageNotFoundError:
        return ""


# --- Écriture vers la réponse -----------------------------------------------------------


_END = object()


class _Pipe(io.RawIOBase):
    """Fichier en écriture seule, utilisé dans un fil : chaque morceau attend une place
    dans la file que la réponse HTTP vide (contre-pression), au plus `stall` secondes."""

    def __init__(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue[Any], stall: float):
        self._loop = loop
        self._queue = queue
        self._stall = stall
        self._aborted = False
        self._pending: concurrent.futures.Future[None] | None = None
        self.sent = 0

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        if self._aborted:
            raise BrokenPipeError
        chunk = bytes(data)
        if chunk:
            put = asyncio.wait_for(self._queue.put(chunk), self._stall)
            self._pending = asyncio.run_coroutine_threadsafe(put, self._loop)
            self._pending.result()
            self.sent += len(chunk)
        return len(chunk)

    def abort(self) -> None:
        """Arrête le fil qui écrit encore (sauvegarde annulée) : sans cela, il resterait
        bloqué jusqu'à `stall` secondes à chaque écriture, un fil du pool tenu pour rien."""
        self._aborted = True
        if self._pending is not None:
            self._pending.cancel()


@dataclass
class _Entry:
    """Une entrée du zip en cours d'écriture, avec son empreinte (piège 10)."""

    handle: Any
    digest: Any = field(default_factory=hashlib.sha256)
    size: int = 0

    def write(self, data: bytes) -> None:
        self.digest.update(data)
        self.size += len(data)
        self.handle.write(data)


class _HashingFile(io.RawIOBase):
    """Ce que `tarfile` écrit, compté et haché avant d'aller dans l'entrée du zip."""

    def __init__(self, entry: _Entry):
        self._entry = entry

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        chunk = bytes(data)
        self._entry.write(chunk)
        return len(chunk)


# --- Volumes ----------------------------------------------------------------------------


@dataclass
class _VolumeReport:
    files: list[dict[str, object]] = field(default_factory=list)
    skipped_locks: int = 0


def _is_linked_worktree(directory: Path) -> bool:
    # Un `git worktree` (vue d'un brouillon, copie temporaire de publication) a un FICHIER
    # `.git` : il se refait depuis le dépôt et le brouillon en base, et ses commandes
    # écrivent hors du dossier de l'espace suspendu. Le dépôt principal a un dossier `.git`.
    return (directory / ".git").is_file()


def _add_member(tar: tarfile.TarFile, path: Path, arcname: str, report: _VolumeReport) -> None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return  # disparu pendant le parcours (vue ou cliché retiré) : rien à garder
    if stat.S_ISREG(mode):
        # Ouvert d'abord, décrit ensuite par son descripteur : un fichier remplacé entre les
        # deux (`os.replace` d'un cliché) est copié tel qu'ouvert, taille et contenu d'accord.
        try:
            handle = path.open("rb")
        except FileNotFoundError:
            return
        with handle:
            info = tar.gettarinfo(arcname=arcname, fileobj=handle)
            tar.addfile(info, handle)
        report.files.append({"path": arcname, "size": info.size})
    elif stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
        # Lien symbolique gardé comme lien, jamais suivi (piège 7).
        tar.add(path, arcname=arcname, recursive=False)
    # Ni tube ni socket : rien qui se restaure.


def _children(root: Path) -> list[Path]:
    return sorted(root.iterdir()) if root.is_dir() else []


def _excluded(path: Path, excluded: frozenset[Path]) -> bool:
    # Un lien symbolique est gardé comme lien, même s'il pointe vers un dossier écarté.
    return not path.is_symlink() and path.resolve() in excluded


def _add_tree(
    tar: tarfile.TarFile, root: Path, top: Path, excluded: frozenset[Path], report: _VolumeReport
) -> None:
    """Ajoute `top` (sous `root`) et tout ce qu'il contient, sans suivre les liens."""

    def arc(path: Path) -> str:
        return path.relative_to(root).as_posix()

    _add_member(tar, top, arc(top), report)
    if top.is_symlink() or not top.is_dir():
        return
    for current, dirs, files in os.walk(top, followlinks=False):
        here = Path(current)
        kept = []
        for name in sorted(dirs):
            child = here / name
            if _excluded(child, excluded) or _is_linked_worktree(child):
                continue
            _add_member(tar, child, arc(child), report)
            if not child.is_symlink():  # un lien vers un dossier : gardé comme lien
                kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            if name.endswith(".lock"):
                # Piège 6 : un `index.lock` restauré bloque l'espace (« another git
                # process seems to be running »). Git suspendu, il n'en reste que d'un
                # arrêt brutal.
                report.skipped_locks += 1
                continue
            _add_member(tar, here / name, arc(here / name), report)


# --- La sauvegarde ----------------------------------------------------------------------


@dataclass
class BackupResult:
    filename: str
    size: int = 0
    complete: bool = False


Finished = Callable[[BackupResult], Awaitable[None]]


class Backup:
    """Une sauvegarde en cours : verrou tenu, production lancée dès `begin`."""

    def __init__(
        self,
        conn: asyncpg.Connection,
        settings: Settings,
        at: datetime,
        *,
        on_finished: Finished | None = None,
        after_snapshot: Callable[[], Awaitable[None]] | None = None,
        git_wait_seconds: float = GIT_WAIT_SECONDS,
        stall_seconds: float = STALL_SECONDS,
    ) -> None:
        self._conn = conn
        self._settings = settings
        self.at = at
        self.result = BackupResult(archive_filename(at))
        self._on_finished = on_finished
        self._after_snapshot = after_snapshot
        self._git_wait = git_wait_seconds
        self._stall = stall_seconds
        self._queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=QUEUE_CHUNKS)
        self._task: asyncio.Task[None] | None = None
        # L'issue est connue (fin ou erreur remise à la file) : la réponse qui s'arrête
        # ensuite ne doit plus annuler la tâche, qui inscrit encore l'audit.
        self._settled = False
        # Fichiers ouverts du zip, du plus ancien au plus récent : refermés à la main sur
        # une erreur, sans quoi leur ramassage écrirait plus tard dans un flux fermé.
        self._open: list[Any] = []
        self._finished = asyncio.Event()

    @classmethod
    async def begin(cls, settings: Settings, **options: Any) -> Backup:
        """Prend le verrou des sauvegardes sur une connexion à part (ni le pool ni la
        connexion de la requête ne sont tenus le temps du téléchargement), puis lance la
        production. `BackupBusyError` si une sauvegarde tourne déjà.

        La production est une tâche à part, pas le générateur de la réponse : si la
        réponse n'est jamais lue (client parti avant le premier octet), le générateur ne
        démarre pas et ne rendrait rien ; la tâche, elle, s'arrête au bout de
        `stall_seconds` et rend verrou, instantané et pause de git."""
        conn = await asyncpg.connect(settings.asyncpg_dsn())
        try:
            if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", BACKUP_LOCK_KEY):
                raise BackupBusyError
        except BaseException:
            await conn.close()
            raise
        backup = cls(conn, settings, datetime.now(UTC), **options)
        backup._task = asyncio.create_task(backup._produce())
        return backup

    async def finished(self) -> BackupResult:
        """Attend la fin de la production (réussie ou non) et de `on_finished`."""
        await self._finished.wait()
        return self.result

    async def stream(self) -> AsyncIterator[bytes]:
        """Ce que la réponse HTTP envoie. Interrompue (client parti), elle arrête la
        production, qui rend verrou et pause."""
        try:
            while True:
                item = await self._queue.get()
                if item is _END:
                    return
                if isinstance(item, BaseException):
                    # Coupe la connexion : le navigateur voit un téléchargement en échec,
                    # pas un fichier terminé (piège 10).
                    raise item
                yield item
        finally:
            if not self._settled and self._task is not None and not self._task.done():
                self._task.cancel()
                with contextlib.suppress(BaseException):
                    await self._task

    async def _produce(self) -> None:
        loop = asyncio.get_running_loop()
        pipe = _Pipe(loop, self._queue, self._stall)
        writer = io.BufferedWriter(pipe, CHUNK_BYTES)
        started = time.monotonic()
        try:
            self._open.append(writer)
            archive = await asyncio.to_thread(
                zipfile.ZipFile, writer, "w", zipfile.ZIP_DEFLATED, allowZip64=True
            )
            self._open.append(archive)
            manifest = await self._write_base(archive)
            manifest["volumes"] = await self._write_volumes(archive)
            # Signé une fois complet : toutes les empreintes y sont (ticket bc33ae6b).
            data = await asyncio.to_thread(
                signed_manifest, manifest, self._settings.master_key_bytes()
            )
            # Le manifeste en dernier, puis le répertoire central du zip : une archive sans
            # eux est incomplète (piège 10).
            await asyncio.to_thread(archive.writestr, MANIFEST, data, zipfile.ZIP_DEFLATED)
            await asyncio.to_thread(archive.close)
            await asyncio.to_thread(writer.flush)
            self._open.clear()
            self.result.size = pipe.sent
            self.result.complete = True
            log.info(
                "backup_done",
                bytes=pipe.sent,
                seconds=round(time.monotonic() - started, 1),
                tables=len(manifest["tables"]),
            )
            self._settled = True
            await self._queue.put(_END)
        except BaseException as exc:
            pipe.abort()
            # Le flux est coupé (`abort`) : ces fermetures échouent vite, et c'est voulu.
            for obj in reversed(self._open):
                with contextlib.suppress(BaseException):
                    obj.close()
            self.result.size = pipe.sent
            # Journalisé côté serveur (piège 10) : le navigateur, lui, ne voit qu'une
            # connexion coupée.
            log.error("backup_failed", error=type(exc).__name__, bytes=pipe.sent)
            self._settled = True
            # Place faite pour l'erreur : un client qui lit encore l'apprend.
            while self._queue.full():
                self._queue.get_nowait()
            self._queue.put_nowait(RuntimeError("backup_failed"))
            if not isinstance(exc, Exception):
                raise
        finally:
            # Fermer la connexion rend le verrou consultatif et l'instantané.
            with contextlib.suppress(Exception):
                await self._conn.close()
            if self._on_finished is not None:
                try:
                    await self._on_finished(self.result)
                except Exception:
                    log.warning("backup_finish_hook_failed", exc_info=True)
            self._finished.set()

    # --- base ---

    async def _write_base(self, archive: zipfile.ZipFile) -> dict[str, Any]:
        conn = self._conn
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            # Première requête de la transaction : elle fixe l'instantané.
            tables = await db_list_tables(conn)
            sequences = await db_sequences(conn)
            database = await self._database_info(conn)
            public_url = await conn.fetchval("SELECT public_url FROM signup_settings WHERE id = 1")
            if self._after_snapshot is not None:
                await self._after_snapshot()
            entries = [await self._write_table(archive, table) for table in tables]
        return {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "created_at": self.at.isoformat(),
            "ossie": {
                "version": _ossie_version(),
                "commit": self._settings.build_commit,
                "branch": self._settings.build_branch,
                "built_at": self._settings.build_date,
            },
            "database": database,
            "tables": entries,
            "structure_only": dict(STRUCTURE_ONLY),
            "sequences": [_sequence_payload(s) for s in sequences],
            "key_check": {
                "algorithm": "HMAC-SHA256",
                "label": KEY_CHECK_LABEL.decode("ascii"),
                "value": key_check(self._settings.master_key_bytes()),
            },
            # Piège 17 : l'adresse publique est dans la base ; la restauration sur une autre
            # machine doit la faire revoir.
            "to_review_after_restore": {"public_url": public_url or ""},
        }

    @staticmethod
    async def _database_info(conn: asyncpg.Connection) -> dict[str, Any]:
        last = await conn.fetchrow(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        )
        extensions = await conn.fetch("SELECT extname, extversion FROM pg_extension ORDER BY 1")
        return {
            "schema_version": last["version"] if last else 0,
            "last_migration": last["name"] if last else "",
            "server_version": await conn.fetchval("SHOW server_version"),
            "server_version_num": int(await conn.fetchval("SHOW server_version_num")),
            "encoding": await conn.fetchval("SHOW server_encoding"),
            "schema": await conn.fetchval("SELECT current_schema()"),
            "extensions": [{"name": e["extname"], "version": e["extversion"]} for e in extensions],
            "copy_format": "text",
        }

    async def _write_table(self, archive: zipfile.ZipFile, table: Table) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": table.name,
            "mode": "full" if table.full else "structure",
            "columns": [{"name": c.name, "type": c.type} for c in table.columns],
            "rows": 0,
        }
        if not table.full:
            return payload
        name = f"base/{table.name}.copy"
        handle = await asyncio.to_thread(self._open_entry, archive, name)
        self._open.append(handle)
        entry = _Entry(handle)
        # Les morceaux de COPY sont petits (un paquet réseau) : regroupés avant de passer
        # dans le fil de compression.
        buffer = bytearray()

        async def out(chunk: bytes) -> None:
            buffer.extend(chunk)
            if len(buffer) >= CHUNK_BYTES:
                data = bytes(buffer)
                buffer.clear()
                await asyncio.to_thread(entry.write, data)

        columns = ", ".join(_ident(c.name) for c in table.columns)
        query = f"SELECT {columns} FROM {_ident(table.name)}"  # noqa: S608 — noms du catalogue
        status = await self._conn.copy_from_query(query, output=out, format="text")
        if buffer:
            await asyncio.to_thread(entry.write, bytes(buffer))
        await asyncio.to_thread(handle.close)
        self._open.remove(handle)
        payload.update(
            rows=int(str(status).rsplit(" ", 1)[-1] or 0),
            entry=name,
            bytes=entry.size,
            sha256=entry.digest.hexdigest(),
        )
        return payload

    def _open_entry(self, archive: zipfile.ZipFile, name: str) -> Any:
        info = zipfile.ZipInfo(name, self.at.timetuple()[:6])
        info.compress_type = zipfile.ZIP_DEFLATED
        # ZIP64 d'office : la taille n'est connue qu'à la fin (piège 8). En flux, zipfile
        # écrit un descripteur de données après chaque entrée.
        return archive.open(info, "w", force_zip64=True)

    # --- volumes ---

    async def _write_volumes(self, archive: zipfile.ZipFile) -> list[dict[str, Any]]:
        settings = self._settings
        work = settings.work_volume_path
        snapshots = settings.snapshots_volume_path or work / ".cliches"
        worktrees = settings.worktrees_volume_path or work / ".worktrees"
        # Ce qui vit sous `work` sans en faire partie : les clichés (leur propre partie),
        # les espaces temporaires et le code des sources (hors archive, décision de
        # l'epic : volumes `work` et `snapshots` seulement).
        # Le dossier d'une restauration (ticket 2f779193) non plus : envoi, extraction en
        # cours, fichier témoin.
        nested = frozenset(
            p.resolve()
            for p in (snapshots, worktrees, settings.sources_volume_path, work / RESTORE_DIRNAME)
            if p.resolve() != work.resolve()
        )
        return [
            await self._write_volume(archive, "work", work, nested, worktrees),
            # `tmp/` des clichés : des écritures en cours, jamais servies.
            await self._write_volume(
                archive,
                "snapshots",
                snapshots,
                frozenset({(snapshots / "tmp").resolve(), (snapshots / RESTORE_DIRNAME).resolve()}),
                None,
            ),
        ]

    async def _write_volume(
        self,
        archive: zipfile.ZipFile,
        name: str,
        root: Path,
        excluded: frozenset[Path],
        worktrees: Path | None,
    ) -> dict[str, Any]:
        entry_name = f"volumes/{name}.tar"
        # Piège 7 : un tar dans le zip garde droits, propriétaire et liens, ce qu'un zip ne
        # garde pas ; et une seule entrée zip, quel que soit le nombre de fichiers (piège 8).
        handle = await asyncio.to_thread(self._open_entry, archive, entry_name)
        self._open.append(handle)
        entry = _Entry(handle)
        tar = tarfile.open(fileobj=_HashingFile(entry), mode="w|", format=tarfile.PAX_FORMAT)
        self._open.append(tar)
        report = _VolumeReport()
        children = await asyncio.to_thread(_children, root)
        if worktrees is None:
            # Clichés : écrits par Python, chacun à côté puis remplacé d'un geste, jamais
            # par git. L'index d'abord, les images ensuite : une entrée gardée a son image
            # (créée avant elle), sauf suppression pendant la copie.
            children.sort(key=lambda c: c.name != "index")
        for child in children:
            if _excluded(child, excluded):
                continue
            if worktrees is not None and child.is_dir() and not child.is_symlink():
                if not _is_linked_worktree(child):
                    await self._copy_space(tar, root, child, excluded, report, worktrees)
                continue
            await asyncio.to_thread(_add_tree, tar, root, child, excluded, report)
        await asyncio.to_thread(tar.close)
        await asyncio.to_thread(handle.close)
        self._open.remove(tar)
        self._open.remove(handle)
        return {
            "name": name,
            "entry": entry_name,
            "bytes": entry.size,
            "sha256": entry.digest.hexdigest(),
            "file_count": len(report.files),
            "files": report.files,
            "skipped_locks": report.skipped_locks,
        }

    async def _copy_space(
        self,
        tar: tarfile.TarFile,
        root: Path,
        top: Path,
        excluded: frozenset[Path],
        report: _VolumeReport,
        worktrees: Path,
    ) -> None:
        # Piège 6 : git suspendu sur cet espace (copies, vues, publications) et sur les
        # espaces temporaires, qui écrivent dans les objets de ses copies, le temps de le
        # copier. Un espace à la fois : les autres restent utilisables. La pause dure ce
        # que dure l'envoi de l'espace au navigateur (contre-pression).
        try:
            async with git_gate().paused([top, worktrees], self._git_wait):
                await asyncio.to_thread(_add_tree, tar, root, top, excluded, report)
        except GitBusyError:
            log.error("backup_git_busy", space=top.name, waited_seconds=self._git_wait)
            raise


def _sequence_payload(seq: SequenceValue) -> dict[str, object]:
    return {"name": seq.name, "last_value": seq.last_value, "is_called": seq.is_called}
