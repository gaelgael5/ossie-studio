"""Suivre l'objet visé par une remarque (epic « Remarques », ticket 5).

Décision de Gael (21/12/2026) : une remarque vaut pour l'**espace** entier, pas pour une
branche ; elle suit les déplacements, renommages et suppressions **publiés sur la branche
de base** de l'espace. Rien de ce qui se passe dans un brouillon ni sur une autre branche
ne la touche.

Deux moments, qui donnent le même résultat dans n'importe quel ordre :

- **Une publication d'Ossie-studio est fusionnée sur la base** (`follow_publication`,
  appelé par `drafts/settle.settle_merged`) : ce qu'elle a publié explique les
  changements. Un objet déplacé ou renommé emmène ses remarques ; un objet supprimé voit
  ses remarques ouvertes **résolues** (message système `object_deleted`) ; une propriété
  visée qui a disparu du fichier publié, de même (`property_deleted`).
- **La vue publiée de la base est comparée à Git** (`follow_published_tree`, appelé par
  `doc_index.service.compare_published`), quelle que soit la façon dont la base a bougé
  (publication, push direct) : un fichier reconnu comme déplacé emmène ses remarques ; une
  remarque ouverte dont le fichier ou la propriété ne se trouve plus devient
  **orpheline** (`orphaned_at`), sans être résolue ; une orpheline dont l'objet est de
  nouveau là ne l'est plus.

Un déplacement se reconnaît comme Git le fait : un fichier qui disparaît et un fichier qui
apparaît au contenu assez proche (`SIMILARITY`, plus strict quand rien ne l'explique), les
paires les plus ressemblantes d'abord, tous les fichiers disparus en concurrence. Un
renommage de propriété n'est pas reconnu (rien dans les fichiers de l'espace ne le dit) :
la propriété est vue supprimée.

Coût : rien n'est lu quand aucune remarque ne vise un fichier touché ; la recherche par
chemin passe par l'index `(space_id, path)`.
"""

from __future__ import annotations

import difflib
import posixpath
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import asyncpg
import structlog

from ossie_studio.authz.kind_rights import carto_kind
from ossie_studio.drafts.store import DraftObject
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.remarks.policy import OBJECT_DELETED, PROPERTY_DELETED
from ossie_studio.remarks.target import object_type_of

log = structlog.get_logger(__name__)

# Lit des contenus par empreinte Git (celles qui manquent sont absentes du résultat).
BlobReader = Callable[[list[str]], Awaitable[dict[str, bytes]]]

# Deux fichiers sont le même objet déplacé quand leurs contenus (lignes) se ressemblent au
# moins à ce point. Pour une publication d'Ossie-studio, le seuil par défaut de Git ; pour
# un changement que rien n'explique (push direct), plus strict : deux objets distincts d'un
# même type, petits fichiers aux lignes communes, se ressemblent vite à moitié, et une
# remarque déplacée sur le mauvais objet est pire qu'une remarque orpheline.
SIMILARITY = 0.5
UNEXPLAINED_SIMILARITY = 0.7
# Au-delà, seuls les fichiers de même nom ou du même répertoire sont comparés : une
# publication qui ajoute des milliers de fichiers ne fait pas des milliers de comparaisons.
MAX_CANDIDATES = 100
# Un fichier plus gros n'est pas comparé (la ressemblance se calcule ligne à ligne).
MAX_COMPARED_BYTES = 1_000_000


@dataclass(frozen=True)
class _Remark:
    id: uuid.UUID
    path: str
    property_path: str | None
    resolved: bool
    orphaned: bool


async def _remarks_of(
    conn: asyncpg.Connection, space_id: uuid.UUID, paths: Iterable[str] | None = None
) -> list[_Remark]:
    only = sorted(set(paths)) if paths is not None else None
    if only is not None and not only:
        return []
    rows = await conn.fetch(
        "SELECT id, path, property_path, resolved_at, orphaned_at FROM remarks "
        "WHERE space_id = $1 AND ($2::text[] IS NULL OR path = ANY($2::text[]))",
        space_id,
        only,
    )
    return [
        _Remark(
            r["id"],
            r["path"],
            r["property_path"],
            r["resolved_at"] is not None,
            r["orphaned_at"] is not None,
        )
        for r in rows
    ]


async def is_base_branch(conn: asyncpg.Connection, branch_id: uuid.UUID) -> bool:
    kind = await conn.fetchval("SELECT kind FROM space_branches WHERE id = $1", branch_id)
    return bool(kind == "base")


# --- Reconnaître ------------------------------------------------------------------------


def _lines(data: bytes) -> list[bytes]:
    return data.splitlines()


def _similarity(old: bytes, new: bytes, threshold: float) -> float:
    if old == new:
        return 1.0
    if len(old) > MAX_COMPARED_BYTES or len(new) > MAX_COMPARED_BYTES:
        return 0.0
    matcher = difflib.SequenceMatcher(None, _lines(old), _lines(new), autojunk=False)
    if matcher.real_quick_ratio() < threshold or matcher.quick_ratio() < threshold:
        return 0.0
    return matcher.ratio()


def _candidates(old_path: str, arrived: Iterable[str]) -> list[str]:
    """Les fichiers arrivés qui peuvent être `old_path` déplacé : même extension ; s'ils
    sont trop nombreux, ceux de même nom (déplacement) ou du même répertoire (renommage)."""
    suffix = posixpath.splitext(old_path)[1]
    same = [p for p in arrived if posixpath.splitext(p)[1] == suffix]
    if len(same) <= MAX_CANDIDATES:
        return same
    name, folder = posixpath.basename(old_path), posixpath.dirname(old_path)
    near = [p for p in same if posixpath.basename(p) == name or posixpath.dirname(p) == folder]
    return near[:MAX_CANDIDATES]


def candidate_paths(gone: Iterable[str], arrived: Iterable[str]) -> set[str]:
    """Les fichiers arrivés à lire pour reconnaître les déplacements de `gone`."""
    pool = list(arrived)
    return {c for old in gone for c in _candidates(old, pool)}


def rival_paths(focus: Iterable[str], removed: Iterable[str], wanted: Iterable[str]) -> set[str]:
    """Les autres fichiers disparus qui peuvent prétendre aux mêmes fichiers arrivés
    (`wanted`) que ceux des remarques (`focus`) : sans eux, un fichier arrivé qui est le
    renommage d'un fichier sans remarque serait attribué à tort à un fichier qui en a une.
    Bornés comme les candidats."""
    targets = list(wanted)
    focused = set(focus)
    pool = [p for p in removed if p not in focused]
    return {r for new in targets for r in _candidates(new, pool)}


def find_renames(
    gone: Mapping[str, bytes], arrived: Mapping[str, bytes], threshold: float = SIMILARITY
) -> dict[str, str]:
    """Ancien chemin → nouveau : les paires (disparu, apparu) sont prises de la plus
    ressemblante à la moins, au-dessus de `threshold` ; chaque fichier ne sert qu'une fois.
    À ressemblance égale, le même nom de fichier l'emporte."""
    pairs: list[tuple[float, bool, str, str]] = []
    for old_path, old in gone.items():
        for new_path in _candidates(old_path, arrived):
            score = _similarity(old, arrived[new_path], threshold)
            if score >= threshold:
                same_name = posixpath.basename(old_path) == posixpath.basename(new_path)
                pairs.append((score, same_name, old_path, new_path))
    pairs.sort(key=lambda p: (-p[0], not p[1], p[2], p[3]))
    renames: dict[str, str] = {}
    taken: set[str] = set()
    for _score, _same, old_path, new_path in pairs:
        if old_path in renames or new_path in taken:
            continue
        renames[old_path] = new_path
        taken.add(new_path)
    return renames


def property_found(content: bytes, property_path: str) -> bool | None:
    """La propriété (`nom`, `proprietes.editeur`…) est-elle dans le fichier ? None si le
    fichier ne se lit pas comme un objet (YAML ou JSON) : on n'en conclut rien. Une clé peut
    contenir un point : le chemin se lit avec la clé la plus longue qui existe."""
    try:
        data = load_schema(content)
    except SchemaReadError:
        return None
    if not isinstance(data, dict):
        return None
    return _walk(data, property_path.split("."))


def _walk(node: Any, parts: list[str]) -> bool:
    if not parts:
        return True
    if isinstance(node, dict):
        for size in range(len(parts), 0, -1):
            key = ".".join(parts[:size])
            if key in node and _walk(node[key], parts[size:]):
                return True
        return False
    # Un indice de liste ne s'écrit qu'en chiffres ASCII : `str.isdigit` accepte aussi des
    # chiffres Unicode (`²`, `①`, `٣`) que `int` ne lit pas, ou lit autrement.
    if isinstance(node, list) and parts[0].isascii() and parts[0].isdigit():
        index = int(parts[0])
        return index < len(node) and _walk(node[index], parts[1:])
    return False


# --- Écrire -----------------------------------------------------------------------------


async def _move(conn: asyncpg.Connection, space_id: uuid.UUID, renames: Mapping[str, str]) -> int:
    """Les remarques (ouvertes comme résolues) de l'ancien chemin pointent le nouveau ; une
    seule instruction, pour qu'une chaîne a → b, b → c se lise sur l'état d'avant."""
    if not renames:
        return 0
    # Un objet qui change de type en se déplaçant emmène le type enregistré avec ses
    # remarques ; une relation garde ceux de ses extrémités.
    old_kinds, new_kinds = [], []
    for old, new in renames.items():
        old_type, new_type = object_type_of(old), object_type_of(new)
        old_kinds.append(carto_kind(old_type, False) if old_type else "")
        new_kinds.append(carto_kind(new_type, False) if new_type else "")
    result: str = await conn.execute(
        "UPDATE remarks r SET path = m.new_path, orphaned_at = NULL, "
        "object_kinds = CASE WHEN r.object_kinds = ARRAY[m.old_kind] AND m.new_kind <> '' "
        "THEN ARRAY[m.new_kind] ELSE r.object_kinds END "
        "FROM unnest($2::text[], $3::text[], $4::text[], $5::text[]) "
        "AS m(old_path, new_path, old_kind, new_kind) "
        "WHERE r.space_id = $1 AND r.path = m.old_path",
        space_id,
        list(renames),
        list(renames.values()),
        old_kinds,
        new_kinds,
    )
    return int(result.split()[-1])


async def _resolve(conn: asyncpg.Connection, remark_ids: list[uuid.UUID], kind: str) -> int:
    """Résout ces remarques encore ouvertes, avec le message système `kind` (sans auteur :
    c'est la publication qui l'explique). Une remarque déjà résolue ne change pas."""
    if not remark_ids:
        return 0
    resolved = await conn.fetch(
        "UPDATE remarks SET resolved_at = now(), resolved_by = NULL, last_activity_at = now() "
        "WHERE id = ANY($1::uuid[]) AND resolved_at IS NULL RETURNING id",
        remark_ids,
    )
    ids = [r["id"] for r in resolved]
    if ids:
        await conn.execute(
            "INSERT INTO remark_messages (remark_id, author_id, author_label, kind, body) "
            "SELECT id, NULL, '', $2, '' FROM unnest($1::uuid[]) AS t(id)",
            ids,
            kind,
        )
    return len(ids)


async def _set_orphaned(
    conn: asyncpg.Connection, remark_ids: list[uuid.UUID], orphaned: bool
) -> int:
    if not remark_ids:
        return 0
    sql = (
        "UPDATE remarks SET orphaned_at = now() "
        "WHERE id = ANY($1::uuid[]) AND resolved_at IS NULL AND orphaned_at IS NULL"
        if orphaned
        else "UPDATE remarks SET orphaned_at = NULL "
        "WHERE id = ANY($1::uuid[]) AND orphaned_at IS NOT NULL"
    )
    result: str = await conn.execute(sql, remark_ids)
    return int(result.split()[-1])


def _after_moves(remarks: list[_Remark], renames: Mapping[str, str]) -> list[_Remark]:
    return [
        _Remark(r.id, renames.get(r.path, r.path), r.property_path, r.resolved, r.orphaned)
        for r in remarks
    ]


# --- Une publication fusionnée sur la base ----------------------------------------------


async def follow_publication(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    objects: Iterable[DraftObject],
    read_old: BlobReader,
) -> None:
    """Une publication d'Ossie-studio vient d'arriver sur la branche de base : ses
    déplacements emmènent les remarques, ses suppressions (d'objet, de propriété visée)
    résolvent les remarques ouvertes. `read_old` lit le contenu d'avant d'un fichier
    supprimé, pour reconnaître un déplacement ; il n'est appelé que si une remarque vise
    un fichier supprimé."""
    objects = list(objects)
    deleted = {o.path: o.base_blob for o in objects if o.content is None and o.base_blob}
    created = {o.path: o.content for o in objects if o.content is not None and not o.base_blob}
    written = {o.path: o.content for o in objects if o.content is not None}
    remarks = await _remarks_of(conn, space_id, [*deleted, *written])
    if not remarks:
        return
    async with conn.transaction():
        targeted = {r.path for r in remarks if r.path in deleted}
        renames: dict[str, str] = {}
        if targeted and created:
            wanted = candidate_paths(targeted, created)
            blobs = {p: deleted[p] for p in targeted | rival_paths(targeted, deleted, wanted)}
            old = await read_old([b for b in blobs.values() if b])
            paired = find_renames(
                {p: old[b] for p, b in blobs.items() if b and b in old},
                {p: c for p, c in created.items() if p in wanted and c is not None},
            )
            renames = {p: n for p, n in paired.items() if p in targeted}
        moved = await _move(conn, space_id, renames)
        remarks = _after_moves(remarks, renames)
        gone = [r.id for r in remarks if r.path in deleted and r.path not in renames.values()]
        objects_deleted = await _resolve(conn, gone, OBJECT_DELETED)
        missing, found = _property_check(remarks, written)
        properties_deleted = await _resolve(conn, missing, PROPERTY_DELETED)
        await _set_orphaned(conn, found, orphaned=False)
    log.info(
        "remarks_followed_publication",
        space_id=str(space_id),
        moved=moved,
        object_deleted=objects_deleted,
        property_deleted=properties_deleted,
    )


def _property_check(
    remarks: list[_Remark], contents: Mapping[str, bytes | None]
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Parmi les remarques non résolues sur ces fichiers : celles dont la propriété ne se
    trouve plus, et celles dont la cible est trouvée (objet entier, ou propriété là)."""
    missing: list[uuid.UUID] = []
    found: list[uuid.UUID] = []
    for remark in remarks:
        content = contents.get(remark.path)
        if remark.resolved or content is None:
            continue
        if remark.property_path is None:
            found.append(remark.id)
            continue
        present = property_found(content, remark.property_path)
        if present is False:
            missing.append(remark.id)
        elif present:
            found.append(remark.id)
    return missing, found


# --- La vue publiée de la base, comparée à Git ------------------------------------------


async def _indexed_blobs(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID
) -> dict[str, str]:
    """Ce que la vue publiée de la branche sait de la tête d'avant : chemin → empreinte."""
    rows = await conn.fetch(
        "SELECT f.path, c.blob FROM doc_index_view v "
        "JOIN doc_index_file f ON f.view_id = v.id "
        "JOIN doc_index_content c ON c.id = f.content_id "
        "WHERE v.space_id = $1 AND v.branch_id = $2 AND v.user_id IS NULL",
        space_id,
        branch_id,
    )
    return {r["path"]: r["blob"] for r in rows}


async def follow_published_tree(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    listing: Mapping[str, str],
    read: BlobReader,
) -> None:
    """La branche `branch_id` vient d'être lue à une nouvelle tête (`listing` : chemin →
    empreinte), AVANT que l'index des documents ne la prenne : la vue publiée dit encore
    ce qu'était la tête d'avant. Sans effet hors de la branche de base. Les remarques
    suivent les déplacements reconnus ; celles dont l'objet ou la propriété ne se trouve
    plus deviennent orphelines ; une orpheline retrouvée ne l'est plus. Rien n'est résolu
    ici : seule une publication explique une suppression (`follow_publication`)."""
    remarks = await _remarks_of(conn, space_id)
    if not remarks or not await is_base_branch(conn, branch_id):
        return
    indexed = await _indexed_blobs(conn, space_id, branch_id)
    async with conn.transaction():
        gone = {r.path for r in remarks if r.path not in listing}
        renames: dict[str, str] = {}
        focus = {p for p in gone if p in indexed}
        if focus:
            arrived = [p for p in listing if p not in indexed]
            wanted = candidate_paths(focus, arrived)
            removed = [p for p in indexed if p not in listing]
            old_blobs = {p: indexed[p] for p in focus | rival_paths(focus, removed, wanted)}
            contents = await read([*old_blobs.values(), *(listing[p] for p in wanted)])
            paired = find_renames(
                {p: contents[b] for p, b in old_blobs.items() if b in contents},
                {p: contents[listing[p]] for p in wanted if listing[p] in contents},
                UNEXPLAINED_SIMILARITY,
            )
            renames = {p: n for p, n in paired.items() if p in focus}
        moved = await _move(conn, space_id, renames)
        remarks = _after_moves(remarks, renames)
        lost = [r.id for r in remarks if not r.resolved and r.path not in listing]
        orphaned = await _set_orphaned(conn, lost, orphaned=True)
        # La propriété visée, relue là où le fichier a changé (ou a été déplacé), et là où
        # la remarque est orpheline (elle peut être retrouvée).
        reread = {
            r.path
            for r in remarks
            if not r.resolved
            and r.path in listing
            and (r.orphaned or r.path in renames.values() or indexed.get(r.path) != listing[r.path])
        }
        contents = await read([listing[p] for p in reread]) if reread else {}
        missing, found = _property_check(
            [r for r in remarks if r.path in reread],
            {p: contents.get(listing[p]) for p in reread},
        )
        orphaned += await _set_orphaned(conn, missing, orphaned=True)
        await _set_orphaned(conn, found, orphaned=False)
    if moved or orphaned:
        log.info("remarks_followed_base", space_id=str(space_id), moved=moved, orphaned=orphaned)
