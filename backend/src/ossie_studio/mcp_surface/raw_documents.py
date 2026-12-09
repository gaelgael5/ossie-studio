"""Les documents raw lus en base par les primitives MCP (epic « Raw hors du dépôt de
travail », ticket 69c297b7).

Raw (ce que la collecte produit sous `sources/<source>/raw/`) quitte le dépôt de travail
et vit en base, par espace (`sources/raw_store.py`) : le raw d'une source est celui de
sa dernière collecte, quelle que soit la branche qui l'a lancée. Les agents le lisent
toujours par `list_documents`, `read_document` et `read_schema`, avec **les mêmes
réponses** (mêmes identités, mêmes champs, même chemin `sources/<source>/raw/<nom>`) :

- les listes reçoivent le raw de la base fusionné aux fichiers de la vue
  (`with_space_raw`, par `with_raw`, règle unique de l'epic) ;
- un document raw se lit en base (`read_raw_file`, `read_entry_point`,
  `read_module_view`), jamais dans le dépôt.

Règles communes :

- **Sources lues** : les types raw en lecture seule (schéma raw, extension raw, point
  d'entrée) lisent le raw de **toutes les sources collectées dans l'espace**, comme
  l'Explorateur (ticket 490a4b3c) : le droit de lire le raw est la capacité de lire les
  sources, pas le fait d'avoir déclaré la source. Les autres lecteurs (vue d'un module,
  qui s'écrit ; assets) ne voient que les sources que la vue déclare (un manifeste dans
  la vue) : une source déclarée ailleurs ou retirée dans le brouillon n'y apparaît pas.
- **Version** : l'empreinte du contenu gardée en base (`raw_objects.checksum`, sha256),
  stable tant que le contenu ne change pas et différente dès qu'une collecte le change.
  C'est celle que l'index du raw donne déjà aux listes (`db_raw_index`) : liste et
  lecture rendent la même, sans relire les contenus. Aucune écriture ne la compare
  (les types raw sont en lecture seule).
- **Brouillon** : raw ne dépend ni de la branche ni du brouillon ; un document pris en
  base n'est jamais `unpublished`, la réponse est la même en `draft` et en vue publiée.
- **Ancres** : les `<module>.view.yaml` portent les ancres choisies à l'écran (ticket
  a1fd0663), travail humain rangé dans Git hors de raw (`sources/<source>/views/`,
  ticket 1e5b3664) : ils se lisent dans la vue de la personne ; les liens du module se
  calculent depuis son schéma en base (`read_module_view`).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import asyncpg

from ossie_studio.doc_index import search
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface import document_type_lists as lists
from ossie_studio.mcp_surface.document_type_base import Document, Location
from ossie_studio.mcp_surface.document_type_stores import ReadOnlyStore, module_view_document
from ossie_studio.parsers.conventions import SCHEMA_SUFFIX
from ossie_studio.read_timing import measured_read
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR, source_rel_dir
from ossie_studio.sources.raw_facts import IndexedSources
from ossie_studio.sources.raw_index import db_raw_index, with_raw
from ossie_studio.sources.raw_store import RawObject, db_get_raw_object, db_list_raw_objects

if TYPE_CHECKING:
    from ossie_studio.mcp_surface.branch import BranchView


class RawReader(Protocol):
    """La lecture d'un document raw en base, pour `read_document` : None s'il n'existe
    pas dans la vue lue. Lève les refus du type de document (DocumentError)."""

    async def __call__(
        self, conn: asyncpg.Connection, bv: BranchView, location: Location
    ) -> Document | None: ...


def from_database(path: str) -> bool:
    """Vrai pour un fichier que `with_raw` prend en base : tout fichier de
    `sources/<source>/raw/`. Même règle que `with_raw`, isolée ici pour les marques du
    brouillon."""
    parts = path.split("/", 3)
    return len(parts) == 4 and parts[0] == SOURCES_DIR and parts[2] == RAW_DIR


def raw_rel(path: str) -> tuple[str, str]:
    """(source, chemin sous `raw/`) d'un chemin `sources/<source>/raw/<chemin>`."""
    _sources, source, _raw, rel = path.split("/", 3)
    return source, rel


async def with_space_raw(
    conn: asyncpg.Connection, space_id: uuid.UUID, snap: Snapshot, *, everything: bool = False
) -> Snapshot:
    """L'instantané d'une vue de l'index, ses fichiers de `raw/` pris en base : ceux des
    sources que la vue déclare, ou de toutes les sources de l'espace avec `everything`
    (voir le module)."""
    declared = None if everything else IndexedSources(snap.files).declared()
    raw = await db_raw_index(conn, space_id, sources=declared)
    return Snapshot(snap.docs, with_raw(snap.files, raw))


async def raw_snapshot(
    conn: asyncpg.Connection,
    bv: BranchView,
    source: str | None = None,
    *,
    everything: bool = False,
) -> Snapshot:
    """Les fichiers des sources de la vue lue (ou d'une seule), avec leurs faits et le raw
    de la base : ce que lisent les listes des types raw."""
    prefix = f"{source_rel_dir(source)}/" if source is not None else f"{SOURCES_DIR}/"
    # Une lecture mesurée : l'index de la vue et le raw en base (ticket 558ea09f).
    async with measured_read("raw_snapshot", space_id=str(bv.space.id)):
        snap = await search.snapshot(conn, await bv.indexed_view(), (), facts_prefix=prefix)
        return await with_space_raw(conn, bv.space.id, snap, everything=everything)


async def source_declared(conn: asyncpg.Connection, bv: BranchView, source: str) -> bool:
    """La vue lue déclare la source (son manifeste y est)."""
    manifest = f"{source_rel_dir(source)}/{MANIFEST_FILENAME}"
    return await search.has_file(conn, await bv.indexed_view(), manifest)


async def raw_object(
    conn: asyncpg.Connection, bv: BranchView, source: str, rel: str, *, everything: bool = False
) -> RawObject | None:
    """Un fichier raw d'une source déclarée dans la vue lue (de toute source collectée
    dans l'espace avec `everything`, ticket 490a4b3c), en base ; None sinon. Une
    lecture mesurée : la vue (manifeste) et le raw en base (ticket 558ea09f)."""
    async with measured_read("raw_object", space_id=str(bv.space.id)):
        if not everything and not await source_declared(conn, bv, source):
            return None
        found = await db_get_raw_object(conn, bv.space.id, source, rel)
        return found.current if found is not None else None


# --- Les lecteurs des types de document raw ------------------------------------------------


async def read_raw_file(
    conn: asyncpg.Connection, bv: BranchView, location: Location
) -> Document | None:
    """Un fichier raw tel quel (schéma raw, extension raw) : son contenu lu (objet pour
    le YAML/JSON, texte s'il est illisible) et l'empreinte de son contenu."""
    assert location.path is not None
    source, rel = raw_rel(location.path)
    found = await raw_object(conn, bv, source, rel, everything=True)
    if found is None:
        return None
    return ReadOnlyStore.readable(found.content.encode("utf-8"), found.checksum, location.path)


async def read_entry_point(
    conn: asyncpg.Connection, bv: BranchView, location: Location
) -> Document | None:
    """Un point d'entrée, calculé comme la liste le calcule (`entry_points_indexed`) :
    sa version est celle de son contenu."""
    source = str(location.identity["source"])
    snap = await raw_snapshot(conn, bv, source, everything=True)
    return lists.entry_point_indexed(snap, location)


async def read_module_view(
    conn: asyncpg.Connection, bv: BranchView, location: Location
) -> Document | None:
    """La vue d'un module : son schéma et les cibles de ses liens en base ; ses ancres
    choisies, le `.view.yaml` de la vue lue sous `sources/<source>/views/` (version :
    son empreinte Git ; vide sans fichier, tout en `auto`)."""
    assert location.path is not None
    source = str(location.identity["source"])
    key = str(location.identity["module"])
    schema = await raw_object(conn, bv, source, f"{key}{SCHEMA_SUFFIX}")
    if schema is None:
        return None
    present = {
        o.path for o in await db_list_raw_objects(conn, bv.space.id, source, with_content=False)
    }

    def person_view(root: Path) -> bytes | None:
        file = root / str(location.path)
        return file.read_bytes() if file.is_file() else None

    data = await bv.read(person_view)
    view = (data, git_blob_sha(data)) if data is not None else None
    return module_view_document(
        location.path, schema.content.encode("utf-8"), present.__contains__, view
    )


# Lecteurs des types raw en lecture seule : leurs listes et leurs lectures voient le raw
# de toutes les sources collectées dans l'espace (ticket 490a4b3c). La vue d'un module
# n'y est pas : elle s'écrit (ancres dans le brouillon), sur une source déclarée.
SPACE_WIDE_READERS: frozenset[RawReader] = frozenset({read_raw_file, read_entry_point})
