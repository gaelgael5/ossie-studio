"""La mise en page du diagramme de classes d'un objet raw, hors de raw (ticket docflow
d3011223, epic dfd37035).

Décision de Gael du 11 décembre 2026 (ticket 27b4eb50) : « La mise en page est gardée à
part et rejouée sur le diagramme recalculé : les boîtes connues gardent leur place, les
nouvelles se placent seules, les disparues s'effacent. » Puis, sur le rangement : « Les raw
sont les seuls à être en base » — la mise en page est du travail humain sur raw : elle vit
dans le dépôt de l'espace, comme les ancres choisies des vues de module
(`sources/module_views.py`), écrite dans le brouillon de la personne et vue par les autres
après publication. Ni table, ni écriture directe dans la branche publiée.

- Fichier : `sources/<source>/views/<clé de l'objet>.class.yaml`, un par objet ouvert au
  centre du diagramme (la clé est le nom du schéma sans `.schema.yaml`, `key_of`). Il sert
  à toutes les profondeurs et à tous les modes de l'Explorateur.
- Contenu : `{version: 1, positions: {<clé de boîte>: {x, y}}}`. La clé d'une boîte est
  l'identifiant de son nœud dans le graphe des références (`DiagramClass.place` :
  `<source>/<fichier>`, ou `/ext:<nom>` pour un type externe), stable d'une collecte à
  l'autre. Le rejeu sur le diagramme recalculé est `ClassDiagram.extend(positions)`.
- Un fichier illisible n'empêche jamais l'affichage (mise en page générée) et n'est jamais
  écrasé (`LayoutUnreadable`, à corriger d'abord).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ossie_studio.diagram_text import position_of
from ossie_studio.parsers.application import key_of
from ossie_studio.parsers.conventions import SchemaReadError, dump_schema, load_schema
from ossie_studio.sources.paths import VIEWS_DIR, source_rel_dir
from ossie_studio.tree_guard import plain_path

LAYOUT_SUFFIX = ".class.yaml"
LAYOUT_VERSION = 1
# Clé d'une boîte de type externe non collecté (`explorer_graph.NodeKey` : `("", "ext:…")`).
EXTERNAL_PREFIX = "/ext:"

Position = dict[str, float | int]


class LayoutUnreadable(ValueError):
    """Le fichier de mise en page ne se lit pas, ou porte autre chose que des positions."""


def class_layout_path(source: str, file: str) -> str:
    """Le fichier de la mise en page du diagramme centré sur l'objet `file` de la source
    `source`, relatif au dépôt de travail. Lève ValueError si le slug est invalide."""
    return f"{source_rel_dir(source)}/{VIEWS_DIR}/{key_of(file)}{LAYOUT_SUFFIX}"


def is_external_key(key: str) -> bool:
    return key.startswith(EXTERNAL_PREFIX) and len(key) > len(EXTERNAL_PREFIX)


def parse_class_layout(text: str) -> dict[str, Position]:
    """Les positions d'un fichier de mise en page, par clé de boîte. Lève LayoutUnreadable
    s'il ne se lit pas ou s'il porte autre chose que `{version: 1, positions: {…}}` avec
    des `{x, y}` en nombres finis."""
    try:
        doc = load_schema(text)
    except SchemaReadError as exc:
        raise LayoutUnreadable(str(exc)) from None
    if (
        not isinstance(doc, Mapping)
        or set(doc) != {"version", "positions"}
        or doc["version"] != LAYOUT_VERSION
        or not isinstance(doc["positions"], Mapping)
    ):
        raise LayoutUnreadable("version et positions attendues")
    found: dict[str, Position] = {}
    for key, value in doc["positions"].items():
        position = position_of(value)
        if position is None or not isinstance(value, Mapping) or set(value) != {"x", "y"}:
            raise LayoutUnreadable(f"positions/{key}")
        found[str(key)] = position
    return found


def read_class_layout(root: Path, rel: str) -> dict[str, Position]:
    """La mise en page rangée dans le fichier `rel` de la copie `root` ; aucune position
    si le fichier n'existe pas. Lève LayoutUnreadable s'il est illisible, LinkedPathError
    (une `OSError`) si son chemin passe par un lien symbolique."""
    file = plain_path(root, root / rel)
    if not file.is_file():
        return {}
    return parse_class_layout(file.read_text(encoding="utf-8"))


def merged_layout(
    stored: Mapping[str, Position],
    sent: Mapping[str, Position],
    exists: Callable[[str], bool],
) -> dict[str, Position]:
    """La mise en page après un enregistrement : chaque position envoyée remplace celle de
    sa boîte ; les autres positions rangées restent (une boîte hors de la profondeur ou du
    plafond affichés garde sa place), sauf celles dont l'objet a disparu de raw."""
    merged = {key: dict(value) for key, value in stored.items() if exists(key)}
    merged.update({key: dict(value) for key, value in sent.items()})
    return dict(sorted(merged.items()))


def store_class_layout(root: Path, rel: str, positions: Mapping[str, Position]) -> None:
    """Range ces positions dans le fichier `rel` de la copie `root` ; aucune position :
    le fichier part. Un fichier inchangé n'est pas réécrit."""
    file = plain_path(root, root / rel)
    if not positions:
        file.unlink(missing_ok=True)
        return
    text = dump_schema(
        {"version": LAYOUT_VERSION, "positions": {k: dict(v) for k, v in positions.items()}}
    )
    if file.is_file() and file.read_text(encoding="utf-8") == text:
        return
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def layout_keys_in(sources: Any) -> set[str]:
    """Les clés de boîte des objets collectés de ces sources (`SourceEntries`)."""
    return {f"{s.slug}/{o.file}" for s in sources for o in s.objects}
