"""Les diagrammes collectés d'un espace (ticket docflow ee2949c2) : ce que les écrans et
les tickets suivants réutilisent sans relire `raw/`.

- **Lister** : `IndexedSource.diagrams()` / `SourceEntries.diagrams` (les faits de
  chaque copie : fichier d'origine, rang, format, genre, titre, éléments, participants
  d'une séquence, erreur), par l'Explorateur (`ensure_index`).
- **Lire le texte intégral** : `diagram_file(slug, path)` donne le fichier de la copie
  dans le dépôt de l'espace (à lire par `DraftWorkdir.read_file`).
- **Chercher** (`search_diagrams`) : par l'index des documents, sur le titre, les
  éléments nommés et le texte (sans casse ni accents) — une recherche sur un nom de
  participant ou de composant trouve les diagrammes qui le citent.

L'import d'une séquence collectée dans la cartographie (ticket 4ddec033) s'appuie sur
ces trois fonctions (genre `sequence`) ; il n'est pas fait ici.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.doc_index import search
from ossie_studio.doc_index.extract import DIAGRAM_DOCUMENT_TYPE
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.parsers.diagrams import DIAGRAMS_DIR, is_copy_path
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.paths import source_rel_dir


def diagram_file(slug: str, path: str) -> str:
    """Le fichier (relatif au dépôt de l'espace) de la copie `path` (chemin sous
    `raw/diagrams/`) de la source `slug`. Lève ValueError pour un slug invalide ou un
    chemin qui n'est pas celui d'une copie (`..`, chemin absolu…)."""
    parts = path.split("/")
    if path.startswith("/") or ".." in parts or "" in parts or not is_copy_path(path):
        raise ValueError("diagram_path_invalid")
    return f"{source_rel_dir(slug)}/{RAW_DIR}/{DIAGRAMS_DIR}/{path}"


def fold(text: str) -> str:
    """Sans casse ni accents (comme la recherche de `list_documents`)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


@dataclass(frozen=True)
class IndexedDiagram:
    """Un diagramme trouvé dans l'index des documents."""

    source: str
    path: str  # sous `raw/diagrams/`
    origin: str
    block: int
    format: str
    kind: str
    title: str
    elements: tuple[str, ...]
    participants: tuple[str, ...]
    error: str = ""

    def payload(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "path": self.path,
            "origin": self.origin,
            "block": self.block,
            "format": self.format,
            "kind": self.kind,
            "title": self.title,
            "elements": list(self.elements),
            "participants": list(self.participants),
            "error": self.error,
        }


def _matches(fields: dict[str, Any], name: str, needle: str) -> bool:
    if not needle:
        return True
    elements = " ".join(str(e) for e in fields.get("elements") or ())
    haystack = f"{name}\n{fields.get('title', '')}\n{elements}\n{fields.get('text', '')}"
    return needle in fold(haystack)


async def search_diagrams(
    conn: asyncpg.Connection,
    key: ViewKey,
    *,
    text: str = "",
    kind: str = "",
    fmt: str = "",
    source: str = "",
) -> list[IndexedDiagram]:
    """Les diagrammes de la vue `key` dont le titre, un élément nommé ou le texte
    contient `text` (sans casse ni accents), filtrés par genre, format et source ; dans
    l'ordre des chemins."""
    snap = await search.snapshot(conn, key, [DIAGRAM_DOCUMENT_TYPE])
    needle = fold(text.strip())
    out: list[IndexedDiagram] = []
    for doc in snap.docs:
        fields = doc.fields
        if source and doc.identity.get("source") != source:
            continue
        if kind and fields.get("kind") != kind:
            continue
        if fmt and fields.get("format") != fmt:
            continue
        if not _matches(fields, doc.name, needle):
            continue
        out.append(
            IndexedDiagram(
                source=str(doc.identity.get("source") or ""),
                path=str(doc.identity.get("path") or ""),
                origin=str(fields.get("origin") or ""),
                block=int(fields.get("block") or 1),
                format=str(fields.get("format") or ""),
                kind=str(fields.get("kind") or ""),
                title=str(fields.get("title") or ""),
                elements=tuple(str(e) for e in fields.get("elements") or ()),
                participants=tuple(str(p) for p in fields.get("participants") or ()),
                error=str(fields.get("error") or ""),
            )
        )
    return out
