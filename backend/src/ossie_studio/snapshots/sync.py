"""Resynchroniser les clichés à la publication (epic be2785a7, ticket 417b9411).

Décision de Gael : une image exposée suit son document, sous le même GUID. À la
publication d'un brouillon, chaque document modifié qui a des clichés est comparé, par
l'empreinte de son contenu, à l'index de chacun d'eux :

- même empreinte (contenu inchangé, ou seul le fichier de pointeurs a bougé) : rien ;
- empreinte différente, sans image recalculée pour ce contenu : **à resynchroniser**, la
  publication est bloquée (`snapshots_stale`) ;
- image recalculée par l'écran pour ce contenu : **resynchronisé**, elle attend la fusion
  (`SnapshotStore.save_pending`) ;
- document supprimé : le lien **va disparaître** à la fusion.

L'image n'est remplacée qu'à la fusion sur la base (`apply_merged`, appelé au règlement
d'une publication fusionnée) : une PR refusée ou retirée laisse l'image exposée telle
quelle, et une correction du relecteur change l'empreinte, donc redemande un recalcul
avant d'accepter (règle d'or du relecteur). Le recalcul se fait dans le navigateur de la
personne qui publie : le serveur range l'image sans la dessiner.

Une publication abandonnée (retirée, refusée, fermée sur la forge) emporte les images
recalculées pour elle au moment de l'abandon (`settle_returned_snapshots`, ticket b4fdd01b).

Un diagramme de datasets (ticket 91a40b5e) n'a pas de fichier de contenu : une publication
le concerne quand elle touche un fichier d'un domaine qu'il lit (`touched_domains`). Renommé
(dataset ou diagramme ajouté), il garde son lien : son pointeur a suivi son fichier de mise
en page, le cliché est comparé sous sa nouvelle clé (`relocations`) et l'index la prend à la
fusion.

Une publication qui ne touche qu'un fichier de réglage que l'image lit hors de son document
(fichier de règles ou étiquettes d'un type pour un modèle, personnalisation DMN pour une
décision, ticket 88dbc03a) concerne les documents exposés qui le lisent
(`touched_settings`) : ils sont retrouvés par l'index des clichés de la branche, comme
pour un objet renommé.

Un cliché pris avec un calcul d'empreinte plus ancien (avant 88dbc03a) est comparé avec ce
calcul (`older_prints`, décision de Gael du 11 décembre 2026) : son image n'est « à
resynchroniser » que si elle a changé selon lui, jamais parce que le calcul a changé. Son
image recalculée est rangée sous l'empreinte du calcul courant, que son entrée prend à la
fusion.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import structlog

from ossie_studio.api.branches import space_credentials
from ossie_studio.cartographie.model import object_location
from ossie_studio.crypto import CryptoService
from ossie_studio.drafts.publications import db_pending_queue, db_snapshot
from ossie_studio.drafts.review_store import db_get_review
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.snapshots.classes import touched_domains
from ossie_studio.snapshots.genres import (
    FINGERPRINT_VERSION,
    GENRES,
    Genre,
    document_of,
    fingerprint,
    genre_of,
    shown_objects,
)
from ossie_studio.snapshots.pointers import read_pointers
from ossie_studio.snapshots.store import Snapshot, SnapshotStore, audit_id
from ossie_studio.spaces.branch_service import db_get_branch

log = structlog.get_logger(__name__)

STALE = "stale"
SYNCED = "synced"
REMOVED = "removed"

# Un document d'un genre : (genre, clé).
Document = tuple[str, str]
# Un cliché dont le document a été renommé : GUID → (nouvelle clé, empreinte sous elle).
Moves = dict[str, tuple[str, str | None]]
# Un cliché pris avec un calcul d'empreinte plus ancien : GUID → l'empreinte de son document
# sous la racine lue, faite avec ce calcul (None : document absent).
Older = dict[str, str | None]


@dataclass(frozen=True)
class SyncItem:
    snapshot: Snapshot
    state: str
    # L'empreinte du contenu qui va être publié ; None pour un document supprimé.
    fingerprint: str | None
    # La clé du document qui va être publié : celle du cliché, ou la nouvelle quand le
    # document a été renommé (ticket 91a40b5e). L'écran dessine celle-ci.
    key: str = ""

    def __post_init__(self) -> None:
        if not self.key:
            object.__setattr__(self, "key", self.snapshot.key)


def touched_documents(paths: Iterable[str]) -> set[Document]:
    """Les documents dont un fichier de contenu est touché ; le fichier de pointeurs seul
    n'en fait pas partie (critère : il ne déclenche pas de resynchronisation)."""
    found: set[Document] = set()
    for path in paths:
        document = document_of(path)
        if document is not None:
            found.add((document[0].slug, document[1]))
    return found


def touched_objects(paths: Iterable[str]) -> frozenset[str]:
    """Les fichiers d'objets de la cartographie touchés (ticket 540dbded) : renommer un
    objet change l'image des documents qui montrent son nom, sans toucher à leurs fichiers."""
    return frozenset(path for path in paths if object_location(path) is not None)


def touched_settings(paths: Iterable[str]) -> frozenset[str]:
    """Les fichiers de réglage touchés dont un genre suit la publication (ticket 88dbc03a) :
    l'image d'un de ses documents peut changer sans que ses fichiers bougent."""
    watches = [g.watches for g in GENRES.values() if g.watches is not None]
    return frozenset(path for path in paths if any(watch(path) for watch in watches))


def touched(
    paths: Iterable[str],
) -> tuple[set[Document], frozenset[str], frozenset[str], frozenset[str]]:
    """Ce qu'une publication touche : documents, objets de la cartographie, domaines et
    fichiers de réglage."""
    paths = list(paths)
    return (
        touched_documents(paths),
        touched_objects(paths),
        touched_domains(paths),
        touched_settings(paths),
    )


def _watches(slug: str, settings: frozenset[str]) -> bool:
    genre = genre_of(slug)
    return (
        genre is not None
        and genre.watches is not None
        and any(genre.watches(path) for path in settings)
    )


def _shows_names(slug: str) -> bool:
    genre = genre_of(slug)
    return genre is not None and genre.shows is not None


def _reads_domains(slug: str) -> bool:
    genre = genre_of(slug)
    return genre is not None and genre.domains is not None


def candidates(
    store: SnapshotStore,
    space_id: str,
    branch_id: str,
    documents: set[Document],
    objects: frozenset[str] = frozenset(),
    domains: frozenset[str] = frozenset(),
    settings: frozenset[str] = frozenset(),
) -> dict[Document, list[Snapshot]]:
    """Les clichés de ces documents sur la branche, en une lecture de l'index. Quand des
    objets sont touchés, aussi ceux des documents dont l'image montre des noms d'objets ;
    quand des domaines le sont, ceux des diagrammes de datasets (ticket 91a40b5e) ; quand
    des fichiers de réglage le sont, ceux des genres qui les suivent (ticket 88dbc03a) :
    `concerned` garde ceux qui en montrent ou en lisent un de touché. Seuls les documents
    exposés de la branche sont relus, jamais toute la cartographie ni tous les domaines."""
    found: dict[Document, list[Snapshot]] = {}
    for snapshot in store.entries():
        document = (snapshot.genre, snapshot.key)
        if (snapshot.space_id, snapshot.branch_id) == (space_id, branch_id) and (
            document in documents
            or (bool(objects) and _shows_names(snapshot.genre))
            or (bool(domains) and _reads_domains(snapshot.genre))
            or (bool(settings) and _watches(snapshot.genre, settings))
        ):
            found.setdefault(document, []).append(snapshot)
    for snapshots in found.values():
        snapshots.sort(key=lambda s: (s.created_at, s.id))
    return found


def shows_touched(root: Path, document: Document, objects: frozenset[str]) -> bool:
    """L'image du document montre-t-elle le nom d'un de ces objets, lu sous `root` ? Un
    objet introuvable (supprimé, clé devenue ambiguë) est reconnu par sa clé, que porte le
    nom de son fichier."""
    genre = genre_of(document[0])
    if genre is None or genre.shows is None or not objects:
        return False
    stems = {place[1] for path in objects if (place := object_location(path)) is not None}
    return any(
        rel in objects if rel is not None else spot.key.lower() in stems
        for spot, rel in shown_objects(root, genre, document[1])
    )


def reads_touched(root: Path, document: Document, domains: frozenset[str]) -> bool:
    """Le document généré (diagramme de datasets) lit-il un de ces domaines, sous `root` ?"""
    genre = genre_of(document[0])
    if genre is None or genre.domains is None or not domains:
        return False
    return bool(genre.domains(root, document[1]) & domains)


def reads_settings(root: Path, document: Document, settings: frozenset[str]) -> bool:
    """L'image du document lit-elle un de ces fichiers de réglage, sous `root` ?"""
    genre = genre_of(document[0])
    if genre is None or genre.settings is None or not settings:
        return False
    return bool(genre.settings(root, document[1]) & settings)


def concerned(
    root: Path,
    found: dict[Document, list[Snapshot]],
    documents: set[Document],
    objects: frozenset[str],
    domains: frozenset[str] = frozenset(),
    settings: frozenset[str] = frozenset(),
) -> dict[Document, list[Snapshot]]:
    """Parmi les clichés candidats, ceux que la publication concerne : document touché,
    image qui montre le nom d'un objet touché, diagramme qui lit un domaine touché, ou image
    qui lit un fichier de réglage touché (règles, étiquettes, personnalisation DMN). Un
    document exposé qui ne montre aucun objet touché n'est pas concerné, même si son contenu
    a changé hors d'Ossie (il garde son image jusqu'à une publication qui le touche,
    décision du 10 décembre)."""
    return {
        document: snapshots
        for document, snapshots in found.items()
        if document in documents
        or shows_touched(root, document, objects)
        or reads_touched(root, document, domains)
        or reads_settings(root, document, settings)
    }


def fingerprints(root: Path, documents: set[Document]) -> dict[Document, str | None]:
    """L'empreinte de chaque document sous `root` (None : absent)."""
    prints: dict[Document, str | None] = {}
    for slug, key in documents:
        genre = genre_of(slug)
        prints[(slug, key)] = fingerprint(root, genre, key) if genre is not None else None
    return prints


def relocations(root: Path, found: dict[Document, list[Snapshot]]) -> Moves:
    """Les clichés dont le GUID n'est plus dans le fichier de pointeurs de leur document
    sous `root`, mais dans celui d'un autre document du même genre : le document a été
    renommé, son pointeur l'a suivi (ticket 91a40b5e). Chacun avec sa nouvelle clé et
    l'empreinte sous elle. Seuls les genres qui le permettent (`relocate`) sont relus."""
    moves: Moves = {}
    for (slug, key), snapshots in found.items():
        genre = genre_of(slug)
        if genre is None or genre.relocate is None:
            continue
        for snapshot in snapshots:
            moved = current_key(root, genre, snapshot)
            if moved != key:
                moves[snapshot.id] = (moved, fingerprint(root, genre, moved))
    return moves


def older_prints(
    root: Path, found: dict[Document, list[Snapshot]], moves: Moves | None = None
) -> Older:
    """L'empreinte du document de chaque cliché pris avec un calcul plus ancien que le
    courant, faite avec son calcul, sous la clé qu'il a sous `root` (celle du document
    renommé, `moves`). Un cliché du calcul courant n'y est pas : rien n'est recalculé pour
    lui."""
    older: Older = {}
    for (slug, key), snapshots in found.items():
        genre = genre_of(slug)
        if genre is None:
            continue
        for snapshot in snapshots:
            if snapshot.fingerprint_version != FINGERPRINT_VERSION:
                home = moves[snapshot.id][0] if moves and snapshot.id in moves else key
                older[snapshot.id] = fingerprint(root, genre, home, snapshot.fingerprint_version)
    return older


def _exposed(snapshot: Snapshot, target: str, older: Older | None) -> str | None:
    """L'empreinte du contenu lu, faite avec le calcul du cliché : celle qui se compare à
    la sienne (`target`, du calcul courant, pour un cliché de ce calcul)."""
    if snapshot.fingerprint_version == FINGERPRINT_VERSION or older is None:
        return target
    return older.get(snapshot.id, target)


def _waiting(store: SnapshotStore, snapshot: Snapshot, target: str, exposed: str | None) -> bool:
    """Une image recalculée attend-elle pour ce contenu ? Rangée sous l'empreinte du calcul
    courant, ou, pour une image rangée avant 88dbc03a, sous celle du calcul du cliché."""
    if store.has_pending(snapshot, target):
        return True
    return exposed is not None and exposed != target and store.has_pending(snapshot, exposed)


def current_key(root: Path, genre: Genre, snapshot: Snapshot) -> str:
    """La clé du document du cliché sous `root` : la sienne, ou celle du document renommé
    dont le fichier de pointeurs tient maintenant son GUID (ticket 91a40b5e)."""
    if genre.relocate is None or snapshot.id in read_pointers(root, genre.pointers(snapshot.key)):
        return snapshot.key
    return genre.relocate(root, snapshot.key, snapshot.id) or snapshot.key


def _target(
    snapshot: Snapshot, document: Document, prints: dict[Document, str | None], moves: Moves
) -> tuple[str, str | None]:
    """La clé et l'empreinte du document du cliché sous la racine lue."""
    if snapshot.id in moves:
        return moves[snapshot.id]
    return snapshot.key, prints.get(document)


def classify(
    store: SnapshotStore,
    found: dict[Document, list[Snapshot]],
    prints: dict[Document, str | None],
    moves: Moves | None = None,
    older: Older | None = None,
) -> list[SyncItem]:
    """Ce que la publication demande pour ces clichés ; un cliché à jour n'y est pas (un
    document renommé dont l'image ne change pas non plus : l'index prend sa clé à la
    fusion). Un cliché d'un calcul plus ancien est à jour quand son empreinte est celle du
    contenu selon son calcul (`older`) ; à resynchroniser, il l'est vers l'empreinte du
    calcul courant."""
    items: list[SyncItem] = []
    for document in sorted(found):
        for snapshot in found[document]:
            key, target = _target(snapshot, document, prints, moves or {})
            if target is None:
                items.append(SyncItem(snapshot, REMOVED, None, key))
                continue
            exposed = _exposed(snapshot, target, older)
            if exposed == snapshot.fingerprint:
                continue
            if _waiting(store, snapshot, target, exposed):
                items.append(SyncItem(snapshot, SYNCED, target, key))
            else:
                items.append(SyncItem(snapshot, STALE, target, key))
    return items


def apply_merged(
    store: SnapshotStore,
    found: dict[Document, list[Snapshot]],
    prints: dict[Document, str | None],
    moves: Moves | None = None,
    older: Older | None = None,
) -> tuple[list[str], list[str]]:
    """À la fusion, d'après l'empreinte de chaque document sur la base : l'image recalculée
    pour ce contenu remplace l'image exposée ; un document absent emporte ses clichés
    (décision de Gael : « les liens sont à supprimer »). Un contenu arrivé sans image
    recalculée (modifié hors d'Ossie) garde l'image d'avant. Un document renommé dont le
    pointeur a suivi (`moves`) garde ses clichés, sous sa nouvelle clé. Un cliché d'un calcul
    plus ancien se compare avec son calcul (`older`) ; promu, il prend celui de son image
    recalculée. Rend (promus, supprimés)."""
    promoted: list[str] = []
    deleted: list[str] = []
    for document in sorted(found):
        genre = genre_of(document[0])
        for snapshot in found[document]:
            key, target = _target(snapshot, document, prints, moves or {})
            if target is None:
                store.delete(snapshot.id)
                deleted.append(snapshot.id)
                continue
            current = snapshot
            exposed = _exposed(snapshot, target, older)
            if exposed != snapshot.fingerprint:
                done = store.promote(snapshot, target)
                if done is None and exposed is not None and exposed != target:
                    done = store.promote(snapshot, exposed)
                if done is not None:
                    promoted.append(snapshot.id)
                    current = done
            if key != snapshot.key and genre is not None:
                store.moved(current, key, genre.document(key))
    return promoted, deleted


# --- Le brouillon d'une personne ---------------------------------------------------------


async def draft_sync(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    store: SnapshotStore,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> list[SyncItem]:
    """Ce que le brouillon de la personne demande pour les clichés des documents qu'il
    touche. Sans cliché concerné, rien n'est lu dans la vue : la page de publication ne
    paie rien pour un brouillon qui n'en a pas."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None or draft.space_id != space_id:
        return []
    paths = [path for path, _state in await db_list_object_states(conn, draft.id)]
    documents, objects, domains, settings = touched(paths)
    if not documents and not objects and not domains and not settings:
        return []
    found = await asyncio.to_thread(
        candidates, store, str(space_id), str(branch_id), documents, objects, domains, settings
    )
    if not found:
        return []
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        return []
    space, username, token = await space_credentials(conn, crypto, space_id)
    # Le contenu qui va être publié : la vue avec le brouillon, même si l'écran a demandé
    # la vue publiée pour ses lectures.
    kept, prints, moves, older = await workdir.merged().read_branch(
        space.id, branch.git_ref, space.repo_url, username, token,
        lambda root: _concerned_prints(root, found, documents, objects, domains, settings),
    )  # fmt: skip
    return await asyncio.to_thread(classify, store, kept, prints, moves, older)


def _concerned_prints(
    root: Path,
    found: dict[Document, list[Snapshot]],
    documents: set[Document],
    objects: frozenset[str],
    domains: frozenset[str] = frozenset(),
    settings: frozenset[str] = frozenset(),
) -> tuple[dict[Document, list[Snapshot]], dict[Document, str | None], Moves, Older]:
    """Les clichés concernés sous `root`, l'empreinte de leurs documents, ceux qui ont
    suivi leur document renommé, et l'empreinte faite avec leur calcul pour ceux d'un
    calcul plus ancien."""
    kept = concerned(root, found, documents, objects, domains, settings)
    prints = fingerprints(root, set(kept))
    moves = relocations(root, kept)
    return kept, prints, moves, older_prints(root, kept, moves)


async def settle_merged_snapshots(state: Any, access: Any, paths: Iterable[str]) -> None:
    """Après la fusion d'une publication sur la base (`drafts.settle.settle_merged`) : ses
    clichés suivent ce qui est arrivé sur la base. La publication est faite : un échec est
    journalisé sans la faire échouer, et laisse l'image d'avant."""
    store: SnapshotStore | None = getattr(state, "snapshots", None)
    documents, objects, domains, settings = touched(paths)
    if store is None or (not documents and not objects and not domains and not settings):
        return
    try:
        found = await asyncio.to_thread(
            candidates, store, str(access.space_id), str(access.branch_id), documents, objects,
            domains, settings,
        )  # fmt: skip
        if not found:
            return
        kept, prints, moves, older = await state.workdir_manager.read_branch(
            access.space_id, access.slug, access.repo_url, access.read_username,
            access.read_token,
            lambda root: _concerned_prints(root, found, documents, objects, domains, settings),
        )  # fmt: skip
        promoted, deleted = await asyncio.to_thread(apply_merged, store, kept, prints, moves, older)
    except Exception as exc:  # la publication est faite : ne pas la faire échouer
        log.warning("snapshots_settle_failed", error=type(exc).__name__)
        return
    for snapshot_id in promoted:
        log.info("snapshot_resynced", snapshot=audit_id(snapshot_id))
    for snapshot_id in deleted:
        log.info("snapshot_deleted_with_document", snapshot=audit_id(snapshot_id))
    for snapshot_id, (_key, target) in moves.items():
        if target is not None:
            log.info("snapshot_followed_document", snapshot=audit_id(snapshot_id))


# --- Une publication abandonnée (ticket b4fdd01b) ----------------------------------------


async def _in_progress_paths(conn: asyncpg.Connection, branch_id: uuid.UUID) -> list[str]:
    """Ce que touchent les publications encore en cours sur la branche, avec les fichiers
    que leur relecteur a chargés ou corrigés."""
    paths: list[str] = []
    for publication in await db_pending_queue(conn, branch_id):
        paths += [o.path for o in await db_snapshot(conn, publication.id)]
        review = await db_get_review(conn, publication.id)
        if review is not None:
            paths += list(review.loaded)
    return paths


# Ce qu'une publication touche : documents, objets de la cartographie, puis domaines
# (ticket 91a40b5e) et fichiers de réglage (ticket 88dbc03a), facultatifs.
Touched = (
    tuple[set[Document], frozenset[str]]
    | tuple[set[Document], frozenset[str], frozenset[str]]
    | tuple[set[Document], frozenset[str], frozenset[str], frozenset[str]]
)


def abandoned(
    root: Path,
    found: dict[Document, list[Snapshot]],
    mine: Touched,
    theirs: Touched,
) -> list[Snapshot]:
    """Les clichés dont les images en attente partent avec la publication abandonnée : ceux
    des documents qu'elle concernait et qu'aucune publication encore en cours ne concerne.
    Les images en attente sont rangées par cliché et par empreinte, pas par publication :
    une autre publication du même document peut en avoir besoin (même contenu, donc même
    empreinte), elles restent, et partiront à son propre règlement."""
    concerned_by_it = concerned(root, found, *mine)
    still_needed = concerned(root, concerned_by_it, *theirs)
    return [
        snapshot
        for document, snapshots in sorted(concerned_by_it.items())
        if document not in still_needed
        for snapshot in snapshots
    ]


async def settle_returned_snapshots(
    state: Any, conn: asyncpg.Connection, access: Any, paths: Iterable[str]
) -> None:
    """Après l'abandon d'une publication (`drafts.settle.settle_returned` : retirée par son
    auteur, refusée, ou fermée sur la forge et constatée au règlement). Décision de Gael du
    10 décembre 2026 : « une PR abandonnée supprime les images au moment où on abandonne,
    sinon ça reste sur le disque avec le reste ». Seules les images en attente partent :
    l'image exposée et l'entrée d'index ne bougent jamais (le site tiers garde l'image en
    place). Rejouable ; un échec (forge, disque) est journalisé sans faire échouer le
    retrait de la publication."""
    store: SnapshotStore | None = getattr(state, "snapshots", None)
    documents, objects, domains, settings = touched(paths)
    if store is None or (not documents and not objects and not domains and not settings):
        return
    try:
        found = await asyncio.to_thread(
            candidates, store, str(access.space_id), str(access.branch_id), documents, objects,
            domains, settings,
        )  # fmt: skip
        found = {
            document: waiting
            for document, snapshots in found.items()
            if (waiting := [s for s in snapshots if store.has_any_pending(s.id)])
        }
        if not found:
            return
        others = await _in_progress_paths(conn, access.branch_id)
        mine = (documents, objects, domains, settings)
        theirs = touched(others)
        dropped: list[Snapshot] = await state.workdir_manager.read_branch(
            access.space_id, access.slug, access.repo_url, access.read_username,
            access.read_token, lambda root: abandoned(root, found, mine, theirs),
        )  # fmt: skip
    except Exception as exc:  # le retrait est fait : ne pas le faire échouer
        log.warning("snapshots_return_failed", error=type(exc).__name__)
        return
    for snapshot in dropped:
        if await asyncio.to_thread(store.discard_pending, snapshot.id):
            log.info("snapshot_pending_dropped", snapshot=audit_id(snapshot.id))
        else:
            log.warning("snapshot_pending_drop_failed", snapshot=audit_id(snapshot.id))
