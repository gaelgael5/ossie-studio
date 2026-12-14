"""La recherche par l'index des documents (ticket 06171fd3, epic « Index des documents et
validation avant publication »).

Gael : l'index est « un outil de validation **et un outil de recherche** ». Ce module lit
l'index d'une vue (branche publiée, ou brouillon d'une personne) sans parcourir le
dépôt :
- `snapshot` : les documents de certains types, avec leur fichier et sa version
  (empreinte Git) — de quoi bâtir une liste (`list_documents`, écrans) ;
- `citing` : les fichiers qui citent une identité (recherche inverse sur les références
  sortantes) — « qui utilise ce document » ; `holding` (`holding_any`) : ceux qui la
  portent (une de ces identités) ;
- `find` : les documents d'un type dont l'identité contient une identité partielle
  (une clé de cartographie sans son type, par exemple).

Fraîcheur : le contenu indexé d'un fichier est mis à jour à l'enregistrement (avant
toute validation), et la vue est comparée de nouveau à Git quand la tête de la branche
a bougé (`DraftWorkdir.indexed_view`). La recherche est donc à jour même quand la
validation ne l'est pas encore.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from ossie_studio.doc_index.store import ViewKey


@dataclass(frozen=True)
class IndexedDoc:
    """Un document de la vue, tel que l'index le connaît."""

    path: str
    blob: str
    document_type: str
    identity: dict[str, Any]
    name: str
    fields: dict[str, Any] = field(default_factory=dict)


def _path_order(path: str) -> tuple[str, ...]:
    """L'ordre de `sorted(Path.rglob(...))` : par segments du chemin, octet par octet
    (l'ordre du texte en base dépend de sa collation)."""
    return tuple(path.split("/"))


@dataclass(frozen=True)
class Snapshot:
    """Les documents de quelques types dans une vue, dans l'ordre des chemins ; et,
    si demandé, les fichiers sous un préfixe avec leurs faits (chemin → empreinte,
    faits ; ticket 4618ee38)."""

    docs: tuple[IndexedDoc, ...] = ()
    files: Mapping[str, tuple[str, dict[str, Any] | None]] = field(default_factory=dict)

    def of(self, document_type: str) -> list[IndexedDoc]:
        return [d for d in self.docs if d.document_type == document_type]


def _json(raw: object) -> Any:
    return json.loads(raw) if isinstance(raw, str) else raw


async def _view_id(conn: asyncpg.Connection, key: ViewKey) -> int | None:
    found: int | None = await conn.fetchval(
        "SELECT id FROM doc_index_view "
        "WHERE space_id = $1 AND branch_id = $2 AND user_id IS NOT DISTINCT FROM $3",
        key.space_id,
        key.branch_id,
        key.user_id,
    )
    return found


async def facts_under(
    conn: asyncpg.Connection, view_id: int, prefix: str | tuple[str, ...]
) -> dict[str, tuple[str, dict[str, Any] | None]]:
    """Les fichiers de la vue sous `prefix` (ou sous l'un des préfixes), avec leur
    empreinte et leurs faits."""
    prefixes = [prefix] if isinstance(prefix, str) else list(prefix)
    rows = await conn.fetch(
        """
        SELECT f.path, c.blob, c.facts
        FROM doc_index_file f JOIN doc_index_content c ON c.id = f.content_id
        WHERE f.view_id = $1
          AND EXISTS (SELECT 1 FROM unnest($2::text[]) AS p(prefix)
                      WHERE starts_with(f.path, p.prefix))
        """,
        view_id,
        prefixes,
    )
    return {r["path"]: (r["blob"], _json(r["facts"])) for r in rows}


async def has_file(conn: asyncpg.Connection, key: ViewKey, path: str) -> bool:
    """Le fichier `path` est dans la vue `key` (False si la vue n'existe pas)."""
    view_id = await _view_id(conn, key)
    if view_id is None:
        return False
    found: bool = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM doc_index_file WHERE view_id = $1 AND path = $2)",
        view_id,
        path,
    )
    return found


_UNDER = """
    EXISTS (SELECT 1 FROM unnest($2::text[]) AS p(prefix) WHERE starts_with(f.path, p.prefix))
"""


async def view_digest(
    conn: asyncpg.Connection, key: ViewKey, prefixes: tuple[str, ...]
) -> str | None:
    """Une empreinte des fichiers de la vue sous ces préfixes (chemins et empreintes de
    contenu) : elle change dès qu'un de ces fichiers change. None si la vue n'existe pas.
    Sert aux calculs gardés en mémoire sur une vue (Explorateur raw, ticket ae14a99b)."""
    view_id = await _view_id(conn, key)
    if view_id is None:
        return None
    digest: str = await conn.fetchval(
        f"""
        SELECT md5(coalesce(
            string_agg(f.path || ' ' || c.blob, E'\\n' ORDER BY f.path COLLATE "C"), ''))
        FROM doc_index_file f JOIN doc_index_content c ON c.id = f.content_id
        WHERE f.view_id = $1 AND {_UNDER}
        """,  # noqa: S608 — `_UNDER` est une constante
        view_id,
        list(prefixes),
    )
    return digest


async def fact_under(
    conn: asyncpg.Connection, key: ViewKey, prefixes: tuple[str, ...], fact: str
) -> dict[str, Any]:
    """Un seul fait des fichiers de la vue sous ces préfixes : chemin → sa valeur (None si
    le fichier ne l'a pas). Seul ce fait est lu, pas les faits entiers (le texte utile
    pour le glossaire, ticket c56a976a, sans le texte des documents)."""
    view_id = await _view_id(conn, key)
    if view_id is None:
        return {}
    rows = await conn.fetch(
        f"""
        SELECT f.path, jsonb_build_array(c.facts -> $3::text) AS fact
        FROM doc_index_file f JOIN doc_index_content c ON c.id = f.content_id
        WHERE f.view_id = $1 AND {_UNDER}
        """,  # noqa: S608 — `_UNDER` est une constante
        view_id,
        list(prefixes),
        fact,
    )
    # Dans un tableau : un fait qui est un texte reste un texte, décodé ou non par la
    # connexion.
    return {r["path"]: _json(r["fact"])[0] for r in rows}


async def blobs_under(conn: asyncpg.Connection, key: ViewKey, prefix: str) -> dict[str, str]:
    """Les fichiers de la vue sous `prefix` et leurs empreintes, sans leurs faits."""
    view_id = await _view_id(conn, key)
    if view_id is None:
        return {}
    rows = await conn.fetch(
        """
        SELECT f.path, c.blob
        FROM doc_index_file f JOIN doc_index_content c ON c.id = f.content_id
        WHERE f.view_id = $1 AND starts_with(f.path, $2)
        """,
        view_id,
        prefix,
    )
    return {r["path"]: r["blob"] for r in rows}


async def snapshot(
    conn: asyncpg.Connection,
    key: ViewKey,
    document_types: Iterable[str],
    facts_prefix: str | tuple[str, ...] | None = None,
) -> Snapshot:
    """Les documents des types demandés dans la vue `key` ; avec `facts_prefix`, les
    fichiers sous ce préfixe (ou ces préfixes) et leurs faits."""
    view_id = await _view_id(conn, key)
    if view_id is None:
        return Snapshot()
    files = await facts_under(conn, view_id, facts_prefix) if facts_prefix else {}
    wanted = sorted(set(document_types))
    if not wanted:
        return Snapshot((), files)
    rows = await conn.fetch(
        """
        SELECT f.path, c.blob, d.doc
        FROM doc_index_file f
        JOIN doc_index_content c ON c.id = f.content_id
        CROSS JOIN LATERAL jsonb_array_elements(c.documents) AS d(doc)
        WHERE f.view_id = $1 AND d.doc->>'document_type' = ANY($2::text[])
        """,
        view_id,
        wanted,
    )
    docs = []
    for r in rows:
        doc = _json(r["doc"])
        docs.append(
            IndexedDoc(
                r["path"],
                r["blob"],
                str(doc.get("document_type") or ""),
                dict(doc.get("identity") or {}),
                str(doc.get("name") or ""),
                dict(doc.get("fields") or {}),
            )
        )
    docs.sort(key=lambda d: _path_order(d.path))
    return Snapshot(tuple(docs), files)


async def _files(
    conn: asyncpg.Connection, key: ViewKey, column: str, values: Iterable[str]
) -> dict[str, list[IndexedDoc]]:
    """Les fichiers de la vue dont `column` (`refs` ou `keys`) contient une des valeurs."""
    view_id = await _view_id(conn, key)
    wanted = sorted(set(values))
    if view_id is None or not wanted:
        return {}
    assert column in ("refs", "keys")
    rows = await conn.fetch(
        f"""
        SELECT f.path, c.blob, c.documents
        FROM doc_index_file f JOIN doc_index_content c ON c.id = f.content_id
        WHERE f.view_id = $1 AND c.{column} && $2::text[]
        """,  # noqa: S608 — colonne choisie parmi deux, valeurs en paramètre
        view_id,
        wanted,
    )
    out: dict[str, list[IndexedDoc]] = {}
    for r in sorted(rows, key=lambda r: _path_order(r["path"])):
        out[r["path"]] = [
            IndexedDoc(
                r["path"],
                r["blob"],
                str(d.get("document_type") or ""),
                dict(d.get("identity") or {}),
                str(d.get("name") or ""),
                dict(d.get("fields") or {}),
            )
            for d in _json(r["documents"]) or []
        ]
    return out


async def citing(
    conn: asyncpg.Connection, key: ViewKey, refs: Iterable[str]
) -> dict[str, list[IndexedDoc]]:
    """Les fichiers de la vue qui citent une de ces identités (clés de l'index, par
    exemple `carto_objet:application/APP-01`) : chemin → ses documents."""
    return await _files(conn, key, "refs", refs)


async def holding(conn: asyncpg.Connection, key: ViewKey, identity_key: str) -> list[IndexedDoc]:
    """Les documents des fichiers de la vue qui portent cette identité."""
    found = await _files(conn, key, "keys", [identity_key])
    return [doc for docs in found.values() for doc in docs]


async def holding_any(
    conn: asyncpg.Connection, key: ViewKey, identity_keys: Iterable[str]
) -> dict[str, list[IndexedDoc]]:
    """Les fichiers de la vue qui portent une de ces identités : chemin → ses documents."""
    return await _files(conn, key, "keys", identity_keys)


def in_path_order(docs: Iterable[IndexedDoc]) -> tuple[IndexedDoc, ...]:
    """Des documents dans l'ordre de `snapshot` (celui des chemins)."""
    return tuple(sorted(docs, key=lambda d: _path_order(d.path)))


async def find(
    conn: asyncpg.Connection, key: ViewKey, document_type: str, identity: Mapping[str, Any]
) -> list[IndexedDoc]:
    """Les documents du type dont l'identité contient `identity` (identité partielle)."""
    found = await snapshot(conn, key, [document_type])
    return [d for d in found.docs if all(d.identity.get(k) == v for k, v in identity.items())]
