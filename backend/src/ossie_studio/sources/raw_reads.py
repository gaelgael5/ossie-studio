"""Le raw de l'espace lu en base pour le travail humain (epic « Raw hors du dépôt de
travail », ticket 8e38a05e).

Retenir un objet, détecter un asset orphelin, revoir un asset dont le raw a changé,
suivre les assets d'un domaine, vérifier les valeurs d'une propriété liée à un
référentiel : tout cela lisait `sources/<source>/raw/` dans la vue de la personne. Le
raw vit maintenant en base, par espace (`sources/raw_store.py`) ; les assets, eux,
restent dans le dépôt. Ce module donne aux lecteurs ce qu'ils lisaient du dépôt :

- `RawState` : les fichiers de la dernière collecte de chaque source (chemin →
  empreinte), et le contenu des seuls fichiers dont une lecture a besoin. Les règles de
  la publication et l'écran d'un domaine travaillent sur une vue (dossier) : l'état
  leur est donné à côté, chargé avant ;
- les schémas d'une source, entiers (retenir, rafraîchir, revoir) ou réduits à ce que
  lisent la curation et les règles de tri (faits gardés en base, sans relire les
  contenus) ;
- les deux états d'une revue : la collecte d'avant et la dernière.

**Asset orphelin** : son objet raw n'existe plus en base pour sa source (`RawState.has`).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from ossie_studio.parsers.conventions import SchemaReadError, is_schema_name, load_schema
from ossie_studio.read_timing import raw_db_read
from ossie_studio.sources.raw_index import db_raw_index
from ossie_studio.sources.raw_store import (
    STATE_NEW,
    db_get_raw_objects,
    db_list_raw_collections,
    db_list_raw_objects,
)

Schemas = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class RawState:
    """L'état raw de l'espace en base : par source, les fichiers de sa dernière collecte
    (chemin relatif à `raw/` → empreinte), et le contenu des fichiers chargés pour une
    lecture (`texts`, par (source, chemin)). Une source jamais collectée n'y est pas.
    `pending` : les sources en attente de publication pour la vue validée (ticket
    15183a72, `sources.pending`), posées par la passe de validation."""

    files: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    texts: Mapping[tuple[str, str], str] = field(default_factory=dict)
    pending: frozenset[str] = frozenset()

    def has(self, source: str, path: str) -> bool:
        """L'objet existe en base pour la source ; sinon, l'asset qui le retient est
        orphelin."""
        return path in self.files.get(source, {})

    def text(self, source: str, path: str) -> str | None:
        """Le contenu d'un fichier chargé ; None s'il n'existe pas ou n'a pas été
        demandé au chargement."""
        return self.texts.get((source, path))

    def fingerprint(self) -> str:
        """Empreinte de l'état : change dès qu'un fichier raw de l'espace apparaît,
        disparaît ou change de contenu (une collecte, une exclusion). Les règles de la
        publication s'en servent pour savoir si leur verdict d'avant tient encore. Les
        sources en attente en font partie : une source abandonnée (le brouillon de l'autre
        supprimé) change le verdict sans que raw ni la vue bougent (ticket 15183a72)."""
        digest = hashlib.sha256()
        for source in sorted(self.files):
            for path, blob in sorted(self.files[source].items()):
                digest.update(f"{source}\0{path}\0{blob}\n".encode())
        for source in sorted(self.pending):
            digest.update(f"pending\0{source}\n".encode())
        return digest.hexdigest()


@raw_db_read
async def db_raw_state(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    texts: Mapping[str, Iterable[str]] | None = None,
) -> RawState:
    """L'état raw de l'espace ; `texts` : par source, les fichiers dont charger le
    contenu (`db_raw_texts`)."""
    files: dict[str, dict[str, str]] = {}
    for collection in await db_list_raw_collections(conn, space_id):
        slug = collection.source_slug
        objects = await db_list_raw_objects(conn, space_id, slug, with_content=False)
        files[slug] = {o.path: o.checksum for o in objects}
    return RawState(files=files, texts=await db_raw_texts(conn, space_id, texts or {}))


@raw_db_read
async def db_raw_texts(
    conn: asyncpg.Connection, space_id: uuid.UUID, wanted: Mapping[str, Iterable[str]]
) -> dict[tuple[str, str], str]:
    """Le contenu des fichiers raw demandés, par source ((source, chemin) → contenu) ;
    les absents n'y sont pas."""
    loaded: dict[tuple[str, str], str] = {}
    for source, paths in sorted(wanted.items()):
        found = await db_get_raw_objects(conn, space_id, source, paths)
        loaded.update({(source, p): v.current.content for p, v in found.items()})
    return loaded


def parse_raw(text: str | None) -> dict[str, Any] | None:
    """Un schéma raw lu ; None s'il manque ou se lit mal (comme un fichier illisible
    de `raw/`, qui était ignoré)."""
    if text is None:
        return None
    try:
        data = load_schema(text)
    except SchemaReadError:
        return None
    return data if isinstance(data, dict) else None


@raw_db_read
async def db_raw_schemas(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, paths: Iterable[str]
) -> Schemas:
    """Les schémas raw nommés d'une source, entiers (nom → schéma) ; un schéma absent
    ou illisible n'y est pas."""
    names = [p for p in dict.fromkeys(paths) if is_schema_name(p)]
    found = await db_get_raw_objects(conn, space_id, slug, names)
    out: Schemas = {}
    for name in names:
        versions = found.get(name)
        schema = parse_raw(versions.current.content) if versions is not None else None
        if schema is not None:
            out[name] = schema
    return out


@raw_db_read
async def db_raw_docs(conn: asyncpg.Connection, space_id: uuid.UUID, slug: str) -> Schemas:
    """Les schémas posés à la racine du raw d'une source, réduits à ce que lisent l'état
    de rétention et les règles de tri (titre, `$id`, nature, fichiers d'origine, noms
    des propriétés) : tirés des faits gardés en base, sans relire les contenus. Un
    schéma illisible n'y est pas. Un objet d'une base porte aussi le nom de son schéma
    SQL, que lit la règle de tri « Schéma SQL » (ticket ad8e0181)."""
    # Import paresseux, comme dans `raw_index` : `raw_facts` lit les modules des
    # sources, dont certains lisent le raw par ce module.
    from ossie_studio.sources.raw_facts import IndexedSources

    index = await db_raw_index(conn, space_id, sources=[slug])
    # Une seule règle pour l'Explorateur, la curation et la revue : les mêmes schémas
    # réduits que `IndexedSource` donne aux deux premiers, schéma SQL compris.
    return IndexedSources(index.files).source(slug).raw_docs()


@raw_db_read
async def db_review_raw(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, retained: Iterable[str]
) -> tuple[Schemas, Schemas]:
    """(collecte d'avant, dernière collecte) des schémas d'une source, pour la revue
    des changements du brut (`curation.build_review`). Les objets retenus (`retained`)
    y sont entiers, dans leurs deux versions ; les autres sont réduits (la revue n'en
    lit que l'existence et ce que lisent les règles de tri). Un objet nouveau à la
    dernière collecte n'existe pas dans celle d'avant."""
    head = await db_raw_docs(conn, space_id, slug)
    new = {
        o.path
        for o in await db_list_raw_objects(conn, space_id, slug, with_content=False)
        if o.state == STATE_NEW
    }
    base = {name: doc for name, doc in head.items() if name not in new}
    names = [n for n in dict.fromkeys(retained) if is_schema_name(n)]
    for name, versions in (await db_get_raw_objects(conn, space_id, slug, names)).items():
        current = parse_raw(versions.current.content)
        previous = parse_raw(versions.previous)
        if current is not None:
            head[name] = current
        if previous is not None:
            base[name] = previous
        else:
            base.pop(name, None)
    return base, head
