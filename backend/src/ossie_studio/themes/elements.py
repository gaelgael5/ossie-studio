"""Les éléments d'un thème tels que l'écran les montre (ticket docflow eae7f3df, epic
« Thèmes ») : le titre d'un élément référencé, et ce qui le range et le dessine.

Deux lectures, toutes deux dans la vue de la personne :

- `ElementReader.element` : **une référence du thème**, lue dans la copie de travail au
  chemin que le format déduit de son identité — une lecture de fichier par référence,
  avec les mêmes fonctions que `format.reference_exists` : ce que l'écran dit cassé est
  ce que le format dit cassé ;
- `candidates` : **tous les éléments qu'on peut ajouter**, lus dans l'index des documents
  (`doc_index`), qui connaît déjà les six types et leur nom. La fenêtre « Ajouter »
  cherche donc sans parcourir le dépôt, et sans index de plus.

Ce qu'un élément porte en plus de son titre :

- un objet de la cartographie : son type (`object_type`, `object_type_title`) et s'il est
  une relation (`relation`) ;
- un document de la Documentation : sa nature (`nature` : local, copie de raw, lien) et
  l'adresse d'un lien (`url`) — de quoi reprendre les pictogrammes de l'espace
  Documentation.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.decision import decision_path, decision_summary
from ossie_studio.cartographie.diagram import diagram_path
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.indexed import indexed_object
from ossie_studio.cartographie.model import object_path
from ossie_studio.cartographie.process import process_path, process_summary
from ossie_studio.cartographie.sequence import (
    annex_path,
    annex_sequence,
    parse_annex,
    sequence_path,
)
from ossie_studio.definitions.format import fold
from ossie_studio.definitions.links import ObjectReader
from ossie_studio.doc_index.search import IndexedDoc, Snapshot
from ossie_studio.documentation import format as documents
from ossie_studio.documentation.indexed import PART_ANNEX, PART_LINK, PART_MARKDOWN
from ossie_studio.themes.format import (
    CARTO_MODEL,
    CARTO_OBJECT,
    DECISION,
    DOCUMENTATION,
    PROCESS,
    REFERENCE_TYPES,
    SEQUENCE,
    Reference,
)

# Le type de document des types de la cartographie, dans l'index : il nomme le type d'un
# objet (« Application »).
CARTO_TYPE = "carto_type"


@dataclass(frozen=True)
class Element:
    """Un élément qu'un thème référence, ou peut référencer : sa référence, son titre, et
    ce que son type y ajoute (voir le module)."""

    reference: Reference
    title: str
    extra: Mapping[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        return {
            "type": self.reference.type,
            "id": self.reference.id,
            "title": self.title,
            **self.extra,
        }

    def matches(self, words: Iterable[str]) -> bool:
        """Tous les mots cherchés (déjà pliés, `fold`) se lisent dans son titre, son
        identité ou le nom de son type."""
        text = fold(
            " ".join([self.title, self.reference.id, str(self.extra.get("object_type_title", ""))])
        )
        return all(word in text for word in words)

    def order(self) -> tuple[str, str]:
        return fold(self.title), self.reference.id


def _document_extra(nature: str, url: str) -> dict[str, Any]:
    return {"nature": nature, "url": url} if nature == documents.NATURE_LINK else {"nature": nature}


# --- Une référence, lue dans la copie de travail --------------------------------------------


def _text(file: Path) -> str | None:
    """Le texte du fichier, ou None s'il manque ou n'est pas en UTF-8."""
    try:
        return file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _model_name(text: str) -> str:
    """Le nom d'un modèle (`nom`), lu sans exiger un modèle valide : un modèle à corriger
    garde son nom dans le thème."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return ""
    name = data.get("nom") if isinstance(data, dict) else None
    return name.strip() if isinstance(name, str) else ""


def _sequence_name(root: Path, key: str) -> str:
    """Le nom d'une séquence : il vit dans son annexe (absente ou illisible : aucun)."""
    try:
        return annex_sequence(parse_annex(_text(root / annex_path(key)))).name
    except CartographieError:
        return ""


def _summary_name(summary: Callable[[str], dict[str, Any]]) -> Callable[[str], str]:
    """Le nom que la liste des processus (ou des décisions) lit dans le fichier."""

    def name(text: str) -> str:
        found = summary(text).get("name")
        return found.strip() if isinstance(found, str) else ""

    return name


# Les éléments d'un seul fichier : son chemin d'après l'identité, et son nom d'après son
# texte.
_FILES: dict[str, tuple[Callable[[str], str], Callable[[str], str]]] = {
    CARTO_MODEL: (diagram_path, _model_name),
    PROCESS: (process_path, _summary_name(process_summary)),
    DECISION: (decision_path, _summary_name(decision_summary)),
}


class ElementReader:
    """Lit les éléments que désignent des références, dans une copie de travail. Garde le
    titre des types de la cartographie déjà lus : un thème cite souvent plusieurs objets
    du même type."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._objects = ObjectReader(root)

    def element(self, reference: Reference) -> Element | None:
        """L'élément que désigne la référence, ou None si elle est cassée : mal formée,
        ou vers un élément qui n'existe pas (ou plus). Un élément sans nom prend son
        identité pour titre."""
        if not reference.is_valid():
            return None
        ident = reference.id
        if reference.type == CARTO_OBJECT:
            return self._object(reference)
        if reference.type == DOCUMENTATION:
            document = documents.find_document(self.root, ident)
            if document is None:
                return None
            extra = _document_extra(document.nature, document.url)
            return Element(reference, document.title, extra)
        if reference.type == SEQUENCE:
            if not (self.root / sequence_path(ident)).is_file():
                return None
            return Element(reference, _sequence_name(self.root, ident) or ident)
        path_of, name_of = _FILES[reference.type]
        file = self.root / path_of(ident)
        if not file.is_file():
            return None
        text = _text(file)
        return Element(reference, (name_of(text) if text is not None else "") or ident)

    def _object(self, reference: Reference) -> Element | None:
        entry = self._objects.entry(reference.id)
        if not entry["found"]:
            return None
        extra = {
            "object_type": entry["type"],
            "object_type_title": entry["type_title"],
            "relation": entry["relation"],
        }
        return Element(reference, entry["name"] or entry["key"], extra)


# --- Tous les éléments d'une vue, lus dans l'index des documents ---------------------------


def index_types(types: Iterable[str]) -> tuple[str, ...]:
    """Les types de document à demander à l'index pour chercher parmi `types` : eux-mêmes,
    et les types de la cartographie quand on cherche des objets (leur titre)."""
    wanted = [t for t in REFERENCE_TYPES if t in set(types)]
    return (*wanted, CARTO_TYPE) if CARTO_OBJECT in wanted else tuple(wanted)


def _objects(snapshot: Snapshot) -> list[Element]:
    """Les objets que le format retrouve : lisibles, et à leur chemin (`type/CLÉ`)."""
    titles = {
        str(doc.identity.get("slug")): str(doc.fields.get("title") or doc.name)
        for doc in snapshot.of(CARTO_TYPE)
    }
    out: dict[str, Element] = {}
    for doc in snapshot.of(CARTO_OBJECT):
        obj = indexed_object(doc)
        if obj is None or obj.ref in out or doc.path != object_path(obj.type, obj.key):
            continue
        extra = {
            "object_type": obj.type,
            "object_type_title": titles.get(obj.type) or obj.type,
            "relation": obj.is_relation,
        }
        out[obj.ref] = Element(Reference(CARTO_OBJECT, obj.ref), obj.name or obj.key, extra)
    return list(out.values())


def _single(snapshot: Snapshot, kind: str, identity: str) -> list[Element]:
    """Les éléments d'un seul fichier : un document de l'index par élément."""
    out = []
    for doc in snapshot.of(kind):
        ident = str(doc.identity.get(identity) or "")
        out.append(Element(Reference(kind, ident), doc.name or ident))
    return out


def _sequences(snapshot: Snapshot) -> list[Element]:
    """Une séquence est son diagramme ; son nom vit dans l'annexe, indexée à part."""
    diagrams: list[str] = []
    names: dict[str, str] = {}
    for doc in snapshot.of(SEQUENCE):
        key = str(doc.identity.get("key") or "")
        if doc.fields.get("part") == "diagram":
            diagrams.append(key)
        elif doc.fields.get("readable"):
            names[key] = doc.name
    return [Element(Reference(SEQUENCE, key), names.get(key) or key) for key in diagrams]


def _documentation(snapshot: Snapshot) -> list[Element]:
    """Les documents de la Documentation, par la règle de `read_tree` : le Markdown
    l'emporte sur un lien de même identité (copie de raw s'il a une annexe), une annexe
    seule n'est pas un document."""
    parts: dict[str, dict[str, IndexedDoc]] = {}
    for doc in snapshot.of(DOCUMENTATION):
        ident = str(doc.identity.get("path") or "")
        parts.setdefault(ident, {})[str(doc.fields.get("part"))] = doc
    out = []
    for ident, found in parts.items():
        markdown, link = found.get(PART_MARKDOWN), found.get(PART_LINK)
        if markdown is not None:
            raw_copy = PART_ANNEX in found
            nature = documents.NATURE_RAW_COPY if raw_copy else documents.NATURE_LOCAL
            extra = _document_extra(nature, "")
            out.append(Element(Reference(DOCUMENTATION, ident), markdown.name or ident, extra))
        elif link is not None:
            url = str(link.fields.get("url") or "")
            extra = _document_extra(documents.NATURE_LINK, url)
            out.append(Element(Reference(DOCUMENTATION, ident), link.name or ident, extra))
    return out


def candidates(snapshot: Snapshot) -> dict[str, list[Element]]:
    """Les éléments de la vue qu'un thème peut référencer, par type (dans l'ordre du
    format), triés par titre : ceux que `format.add_references` accepte. Un type absent
    du cliché (`index_types`) rend une liste vide."""
    found: dict[str, list[Element]] = {
        CARTO_OBJECT: _objects(snapshot),
        CARTO_MODEL: _single(snapshot, CARTO_MODEL, "slug"),
        SEQUENCE: _sequences(snapshot),
        PROCESS: _single(snapshot, PROCESS, "key"),
        DECISION: _single(snapshot, DECISION, "key"),
        DOCUMENTATION: _documentation(snapshot),
    }
    return {
        kind: sorted((e for e in found[kind] if e.reference.is_valid()), key=Element.order)
        for kind in REFERENCE_TYPES
    }
