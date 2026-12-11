"""Le fichier d'extension d'un schéma, pour tout schéma édité dans Ossie-studio (ticket
675c2a5a, epic « Property grid - Socle des affichages de propriété »).

Gael (01/12/2026) : les réglages d'affichage d'une propriété valent pour toute
l'application, pas seulement la cartographie ; et ce qui n'est pas standard JSON Schema
va dans le fichier d'extension, jamais dans le schéma. Le fichier d'extension d'un
schéma est à côté de lui, même nom suffixé `.extend.yaml` :

- type de la cartographie : `cartographie/types/<type>.schema.yaml` →
  `cartographie/types/<type>.extend.yaml` (existant : format et sections inchangés) ;
- modèle d'un référentiel : `referentiels/<nom>/modele.schema.yaml` →
  `referentiels/<nom>/modele.extend.yaml` (nouveau).

Le fichier est fait de sections, chacune écrite par son propriétaire sans toucher aux
autres. La section commune `proprietes` porte, par nom de propriété, ses réglages
d'affichage ; chaque fonctionnalité y ajoute ses clés (`categorie`, `controle`, `unite`,
`condition`…) et une clé inconnue est conservée telle quelle, à la lecture comme à
l'écriture. Quand le schéma change, les réglages suivent une propriété renommée et
disparaissent avec une propriété retirée, de la même façon pour tous les schémas.

Un fichier absent se lit comme vide ; il n'est créé qu'à la première écriture d'un
réglage, et disparaît quand il n'a plus de section. Il suit le circuit Git de l'espace
comme le schéma (écrit dans le même brouillon, publié avec lui).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document
from ossie_studio.tree_guard import is_plain_file, plain_path

SCHEMA_SUFFIX = ".schema.yaml"
EXTEND_SUFFIX = ".extend.yaml"
PROPERTIES_KEY = "proprietes"
# Ordre des sections d'un fichier neuf : catégories, réglages par propriété, liens vers
# les référentiels (ordre fixé par les types de la cartographie) ; les autres ensuite.
SECTION_ORDER = ("categories", PROPERTIES_KEY, "referentiels")

# Les genres de schéma édités dans l'application : le chemin du schéma d'après son nom.
SCHEMA_KINDS: dict[str, str] = {
    "carto_type": "cartographie/types/{name}" + SCHEMA_SUFFIX,
    "referentiel": "referentiels/{name}/modele" + SCHEMA_SUFFIX,
}


class ExtendUnreadable(Exception):
    """Un fichier d'extension illisible ; chaque genre de schéma le traduit dans son
    propre refus nommé."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def schema_path(kind: str, name: str) -> str:
    """Le chemin du schéma d'un genre connu (`SCHEMA_KINDS`)."""
    return SCHEMA_KINDS[kind].format(name=name)


def extend_path_of(schema: str) -> str:
    """Le chemin du fichier d'extension d'un schéma : à côté, même nom suffixé
    `.extend.yaml`."""
    if not schema.endswith(SCHEMA_SUFFIX):
        raise ValueError(f"{schema} : pas un fichier {SCHEMA_SUFFIX}")
    return schema[: -len(SCHEMA_SUFFIX)] + EXTEND_SUFFIX


def read_extend(root: Path, schema: str) -> dict[str, Any]:
    """Le contenu brut du fichier d'extension d'un schéma ({} s'il est absent).
    Illisible : `ExtendUnreadable`."""
    file = root / extend_path_of(schema)
    # Un lien (ou un dossier lié) désigne un fichier du serveur : il n'est pas lu
    # (ticket 792a7773, règle de `tree_guard`).
    if not is_plain_file(root, file):
        return {}
    try:
        data = load_schema(file.read_text(encoding="utf-8"))
    except (SchemaReadError, UnicodeDecodeError) as exc:
        raise ExtendUnreadable(str(exc)) from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ExtendUnreadable("not a mapping")
    return data


def write_sections(root: Path, schema: str, sections: Mapping[str, Any]) -> None:
    """Remplace des sections du fichier d'extension en gardant les autres. Une section
    à None est retirée ; un fichier sans section disparaît. Sur un fichier existant,
    seules les lignes modifiées bougent (aller-retour, ticket 14bb8eb8)."""
    # Un dossier lié ferait supprimer (ou créer) hors de la vue (ticket 792a7773).
    file = plain_path(root, root / extend_path_of(schema))
    data = read_extend(root, schema)
    for key, value in sections.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    if not data:
        file.unlink(missing_ok=True)
        return
    ordered = {k: data[k] for k in SECTION_ORDER if k in data}
    ordered.update({k: v for k, v in data.items() if k not in ordered})
    file.parent.mkdir(parents=True, exist_ok=True)
    write_document(file, ordered, dump_model)


# --- La section `proprietes` -------------------------------------------------------------


def property_settings(data: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Les réglages par propriété du contenu (déjà lu) d'un fichier d'extension, toutes
    clés comprises, dans l'ordre du fichier. Forme illisible : `ExtendUnreadable`."""
    raw = data.get(PROPERTIES_KEY) or {}
    if not isinstance(raw, dict):
        raise ExtendUnreadable(f"{PROPERTIES_KEY} : dictionnaire attendu")
    settings: dict[str, dict[str, Any]] = {}
    for name, entry in raw.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise ExtendUnreadable(f"{PROPERTIES_KEY} : {name} illisible")
        settings[name] = dict(entry)
    return settings


def properties_section(settings: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """La section à écrire : les propriétés qui ont au moins un réglage (None : vide)."""
    section = {name: dict(entry) for name, entry in settings.items() if entry}
    return section or None


def followed(
    settings: Mapping[str, Mapping[str, Any]],
    renames: Mapping[str, str],
    kept: Iterable[str],
) -> dict[str, dict[str, Any]]:
    """Les réglages après un changement du schéma : ceux d'une propriété renommée
    passent sous son nouveau nom, ceux d'une propriété absente de `kept` disparaissent ;
    l'ordre est gardé."""
    names = set(kept)
    out: dict[str, dict[str, Any]] = {}
    for name, entry in settings.items():
        target = renames.get(name, name)
        if target in names:
            out[target] = dict(entry)
    return out


def with_key(
    settings: Mapping[str, Mapping[str, Any]],
    key: str,
    values: Mapping[str, Any],
    order: Iterable[str] = (),
) -> dict[str, dict[str, Any]]:
    """Les réglages où la clé `key` de chaque propriété prend sa valeur dans `values`
    (absente : la clé est retirée) ; les autres clés restent. Une propriété sans plus
    aucun réglage disparaît. `order` : l'ordre des propriétés de `values` (sinon par
    nom) ; les propriétés qui n'ont pas la clé gardent leur place, après elles."""
    entries = {name: dict(entry) for name, entry in settings.items()}
    for entry in entries.values():
        entry.pop(key, None)
    for name, value in values.items():
        entries.setdefault(name, {})[key] = value
    ranked = list(dict.fromkeys([*order, *sorted(values)]))
    first = [n for n in ranked if n in values]
    rest = [n for n in entries if n not in values]
    return {n: entries[n] for n in [*first, *rest] if entries[n]}


def write_property_settings(
    root: Path, schema: str, settings: Mapping[str, Mapping[str, Any]]
) -> None:
    """Écrit la section `proprietes` (vide : retirée), sans toucher aux autres."""
    write_sections(root, schema, {PROPERTIES_KEY: properties_section(settings)})


def follow_schema_change(
    root: Path, schema: str, renames: Mapping[str, str], kept: Iterable[str]
) -> None:
    """Fait suivre les réglages d'un schéma qui vient de changer (renommages,
    retraits) ; rien n'est écrit s'ils ne changent pas."""
    before = property_settings(read_extend(root, schema))
    after = followed(before, renames, kept)
    if after != before:
        write_property_settings(root, schema, after)


# --- Renommages ---------------------------------------------------------------------------

# Ce qui ne fait pas la définition d'une propriété : un éditeur visuel ajoute
# `description: ""` à une propriété qu'on renomme, et changer la description en même
# temps que le nom reste un renommage.
_ANNOTATIONS = frozenset({"description", "title", "examples", "$comment"})


def _shape(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return schema
    return {
        k: _shape(v)
        for k, v in schema.items()
        if k not in _ANNOTATIONS and v not in ("", None) and v != [] and v != {}
    }


def property_renames(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, str]:
    """Les propriétés renommées entre deux versions des propriétés d'un schéma (ticket
    859579bb) : même nombre de propriétés et, à la même position, un nom retiré et un
    nom ajouté de définition identique. Un éditeur visuel garde la position et la
    définition d'une propriété renommée ; une suppression suivie d'un ajout ailleurs, ou
    un renommage avec changement de définition, n'en est pas un."""
    old, new = list(before), list(after)
    if len(old) != len(new):
        return {}
    return {
        o: n
        for o, n in zip(old, new, strict=True)
        if o != n and o not in after and n not in before and _shape(before[o]) == _shape(after[n])
    }
