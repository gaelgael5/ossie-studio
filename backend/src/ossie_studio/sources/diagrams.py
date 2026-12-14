"""Les diagrammes collectés d'un espace (ticket docflow ee2949c2) : ce que les écrans et
les tickets suivants réutilisent sans relire `raw/`.

- **Lister** : `IndexedSource.diagrams()` / `SourceEntries.diagrams` (les faits de
  chaque copie : fichier d'origine, rang, format, genre, titre, éléments, participants
  d'une séquence, erreur), par l'Explorateur (`ensure_index`).
- **Lire le texte intégral** : la copie vit en base avec le raw de sa source (epic
  « Raw hors du dépôt de travail », ticket e9016242), au chemin `diagram_raw_path(path)`
  sous `raw/` (à lire par `explorer_service.raw_text`) ; `diagram_file(slug, path)`
  donne son ancien chemin dans le dépôt, et sert de contrôle d'une origine.
- **Chercher** (`search_diagrams`) : dans les diagrammes de l'Explorateur, sur le titre,
  les éléments nommés et le texte (sans casse ni accents) — une recherche sur un nom de
  participant ou de composant trouve les diagrammes qui le citent.
- **Fichiers inclus** d'un diagramme PlantUML (`diagram_includes`, ticket eb301079) : ce
  que le moteur du navigateur demande pour un `!include` local.

L'import d'une séquence collectée dans la cartographie (ticket 4ddec033) s'appuie sur
ces trois fonctions (genre `sequence`) ; il n'est pas fait ici.
"""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.parsers.diagrams import DIAGRAMS_DIR, DiagramFacts, is_copy_path
from ossie_studio.parsers.plantuml import INCLUDES_DIR, IncludeClosure, walk_includes
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.explorer import SourceEntries
from ossie_studio.sources.explorer_service import raw_texts
from ossie_studio.sources.paths import source_rel_dir


def diagram_raw_path(path: str) -> str:
    """Le chemin, relatif à `raw/`, de la copie `path` (chemin sous `raw/diagrams/`).
    Lève ValueError pour un chemin qui n'est pas celui d'une copie (`..`, chemin
    absolu…)."""
    parts = path.split("/")
    if path.startswith("/") or ".." in parts or "" in parts or not is_copy_path(path):
        raise ValueError("diagram_path_invalid")
    return f"{DIAGRAMS_DIR}/{path}"


def diagram_file(slug: str, path: str) -> str:
    """Le fichier (relatif au dépôt de l'espace) de la copie `path` (chemin sous
    `raw/diagrams/`) de la source `slug`. Lève ValueError pour un slug invalide ou un
    chemin qui n'est pas celui d'une copie (`..`, chemin absolu…)."""
    return f"{source_rel_dir(slug)}/{RAW_DIR}/{diagram_raw_path(path)}"


async def diagram_includes(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, origin: str, text: str
) -> IncludeClosure:
    """Les fichiers qu'inclut un diagramme PlantUML collecté (ticket docflow eb301079),
    lus dans raw (`raw/plantuml-includes/`), de proche en proche et par lots : ceux que
    le lecteur du navigateur fournit au moteur, et ceux qui manquent. Même parcours que
    la collecte (`walk_includes`) : la lecture rend exactement ce qu'elle a copié."""
    walk = walk_includes(origin, text)
    try:
        wanted = next(walk)
        while True:
            found = await raw_texts(conn, space_id, slug, [f"{INCLUDES_DIR}/{p}" for p in wanted])
            wanted = walk.send(
                {p: found[f"{INCLUDES_DIR}/{p}"] for p in wanted if f"{INCLUDES_DIR}/{p}" in found}
            )
    except StopIteration as done:
        closure: IncludeClosure = done.value
        return closure


def fold(text: str) -> str:
    """Sans casse ni accents (comme la recherche de `list_documents`)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


@dataclass(frozen=True)
class IndexedDiagram:
    """Un diagramme trouvé par la recherche."""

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


def _name(diagram: DiagramFacts) -> str:
    """Le nom d'un diagramme : son titre, ou son fichier d'origine et son rang."""
    return diagram.title or f"{diagram.origin.rsplit('/', 1)[-1]} #{diagram.block}"


def _matches(diagram: DiagramFacts, text: str, needle: str) -> bool:
    if not needle:
        return True
    elements = " ".join(diagram.elements)
    haystack = f"{_name(diagram)}\n{diagram.title}\n{elements}\n{text}"
    return needle in fold(haystack)


async def search_diagrams(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    sources: Iterable[SourceEntries],
    *,
    text: str = "",
    kind: str = "",
    fmt: str = "",
    source: str = "",
) -> list[IndexedDiagram]:
    """Les diagrammes des sources de l'Explorateur (`sources`, raw en base) dont le
    titre, un élément nommé ou le texte contient `text` (sans casse ni accents),
    filtrés par genre, format et source ; dans l'ordre des chemins. Le texte des copies
    n'est lu en base que pour une recherche par texte, et seulement pour les diagrammes
    que les filtres retiennent."""
    needle = fold(text.strip())
    out: list[IndexedDiagram] = []
    for entries in sorted(sources, key=lambda s: s.slug):
        if source and entries.slug != source:
            continue
        candidates = [
            d
            for d in entries.diagrams
            if (not kind or d.kind == kind) and (not fmt or d.format == fmt)
        ]
        if not candidates:
            continue
        texts = (
            await raw_texts(
                conn, space_id, entries.slug, [f"{DIAGRAMS_DIR}/{d.path}" for d in candidates]
            )
            if needle
            else {}
        )
        out.extend(
            IndexedDiagram(
                source=entries.slug,
                path=d.path,
                origin=d.origin,
                block=d.block,
                format=d.format,
                kind=d.kind,
                title=d.title,
                elements=d.elements,
                participants=tuple(p.label for p in d.participants),
                error=d.error,
            )
            for d in candidates
            if _matches(d, texts.get(f"{DIAGRAMS_DIR}/{d.path}", ""), needle)
        )
    out.sort(key=lambda d: (d.source, tuple(d.path.split("/"))))
    return out
