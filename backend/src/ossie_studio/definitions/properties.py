"""Une propriété d'un type de la cartographie renvoie à une définition du glossaire (ticket
docflow 0a62d480, epic « Définitions d'entreprise » b4ec4298).

Le renvoi est un réglage de la propriété comme les autres : la clé de la définition, sous
`proprietes.<propriété>.definition` dans le **fichier d'extension du type**
(`cartographie/types/<type>.extend.yaml`, `schema_extend`), jamais dans son JSON Schema
(règle de Gael, ticket 43478978). Il est écrit avec le type, dans le même brouillon ; il
suit une propriété renommée et disparaît avec une propriété retirée, comme tous les
réglages de la section `proprietes`.

Enregistrer un type vérifie seulement ce que l'enregistrement introduit : une clé mal
formée, ou d'une définition absente du brouillon, est refusée ; un renvoi déjà présent vers
une définition supprimée depuis est gardé. La validation avant publication signale ce
renvoi en **avertissement** sur le fichier d'extension du type (`definitions.rules`) ; la
fiche des objets n'affiche rien pour lui.

Rien n'est écrit dans les définitions : la fiche d'une définition retrouve les propriétés
qui y renvoient en lisant les fichiers d'extension des types.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import TYPES_DIR, CartoType, parse_type, type_path
from ossie_studio.definitions.format import definition_path, is_valid_key
from ossie_studio.errors import ApiError
from ossie_studio.schema_extend import (
    EXTEND_SUFFIX,
    ExtendUnreadable,
    property_settings,
    read_extend,
    schema_path,
)

DEFINITION_KEY = "definition"
PROPERTY_DEFINITION_INVALID = "property_definition_invalid"
PROPERTY_DEFINITION_UNKNOWN = "property_definition_unknown"


@dataclass(frozen=True)
class PropertyRef:
    """Un renvoi : la propriété `property` du type `type` renvoie à la définition `key`
    (texte tel qu'écrit dans le fichier ; peut être mal formé, écrit à la main)."""

    type: str
    property: str
    key: str


def _text(value: Any) -> str:
    return value if isinstance(value, str) else str(value)


def type_slugs(root: Path) -> list[str]:
    """Les types qui ont un fichier d'extension, dans l'ordre des noms."""
    folder = root / TYPES_DIR
    if not folder.is_dir():
        return []
    return sorted(
        f.name[: -len(EXTEND_SUFFIX)] for f in folder.glob(f"*{EXTEND_SUFFIX}") if f.is_file()
    )


def extend_file(slug: str) -> str:
    """Le chemin du fichier d'extension d'un type (là où le renvoi est écrit)."""
    return f"{TYPES_DIR}/{slug}{EXTEND_SUFFIX}"


def _settings(root: Path, slug: str) -> dict[str, dict[str, Any]]:
    try:
        return property_settings(read_extend(root, schema_path("carto_type", slug)))
    except ExtendUnreadable:
        return {}  # illisible : déjà signalé par les règles de la cartographie


def property_refs(root: Path) -> Iterator[PropertyRef]:
    """Tous les renvois des types de la vue, type par type, dans l'ordre de leur fichier."""
    for slug in type_slugs(root):
        for name, entry in _settings(root, slug).items():
            if DEFINITION_KEY in entry:
                yield PropertyRef(slug, name, _text(entry[DEFINITION_KEY]))


def definition_exists(root: Path, key: str) -> bool:
    return is_valid_key(key) and (root / definition_path(key)).is_file()


def check_property_definitions(
    root: Path, slug: str, settings: Mapping[str, Mapping[str, Any]] | None
) -> None:
    """Refuse, avant toute écriture, un renvoi que l'enregistrement du type introduit vers
    une clé mal formée ou une définition absente. Un renvoi déjà présent dans le fichier
    (même vers une définition supprimée depuis) est gardé tel quel. None : les réglages du
    fichier sont gardés, rien à vérifier."""
    if settings is None:
        return
    before = {
        _text(entry[DEFINITION_KEY])
        for entry in _settings(root, slug).values()
        if DEFINITION_KEY in entry
    }
    for name, entry in settings.items():
        if DEFINITION_KEY not in entry:
            continue
        value = entry[DEFINITION_KEY]
        key = _text(value)
        if key in before and isinstance(value, str):
            continue
        if not isinstance(value, str) or not is_valid_key(value):
            raise ApiError(PROPERTY_DEFINITION_INVALID, status_code=422, property=name, key=key)
        if not definition_exists(root, value):
            raise ApiError(PROPERTY_DEFINITION_UNKNOWN, status_code=422, property=name, key=key)


@dataclass
class TypeReader:
    """Lit les types cités (titre, titres des propriétés), une fois chacun."""

    root: Path
    _types: dict[str, CartoType | None] = field(default_factory=dict)

    def _type(self, slug: str) -> CartoType | None:
        if slug not in self._types:
            ctype: CartoType | None = None
            try:
                text = (self.root / type_path(slug)).read_text(encoding="utf-8")
                ctype = parse_type(slug, text)
            except (CartographieError, OSError, UnicodeDecodeError):
                pass
            self._types[slug] = ctype
        return self._types[slug]

    def entry(self, ref: PropertyRef) -> dict[str, Any]:
        """Un renvoi, pour la fiche de la définition : le type (et son titre), la
        propriété (et son libellé, vide s'il n'en a pas)."""
        ctype = self._type(ref.type)
        schema = ctype.properties.get(ref.property) if ctype is not None else None
        title = schema.get("title") if isinstance(schema, dict) else None
        return {
            "type": ref.type,
            "type_title": (ctype.title if ctype is not None else "") or ref.type,
            "property": ref.property,
            "property_title": title if isinstance(title, str) else "",
        }


def referring_properties(root: Path, key: str) -> list[dict[str, Any]]:
    """Les propriétés des types qui renvoient à la définition `key`."""
    reader = TypeReader(root)
    return [reader.entry(ref) for ref in property_refs(root) if ref.key == key]
