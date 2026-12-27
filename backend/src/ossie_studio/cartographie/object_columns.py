"""Colonnes et filtres avancés de la vue Objets (ticket 7cbf87be, Gael : « pouvoir
ajouter une propriété alors que celle-ci n'existe pas sur tous les objets, et faire un
filtre sur une valeur de cette propriété. La solution doit être générique »).

Ce module rend, pour la vue, deux choses lues en une fois :

- **les propriétés** : l'union des propriétés des types de la cartographie (attributs
  ArchiMate et propriétés ajoutées). Deux types qui ont une propriété de même nom (même
  clé dans le schéma) donnent une seule entrée, avec la liste des types qui la portent ;
  le genre (`text`, `number`, `date`, `boolean`, `list`) décide des opérateurs de filtre
  proposés à l'écran. `list` : une énumération du schéma, ou une propriété contrainte
  sur un référentiel (lien du fichier d'extension du type) ;
- **les valeurs** : pour chaque objet (`type/CLÉ`), ses valeurs non vides de ces
  propriétés, telles qu'écrites — l'écran filtre et trie (décision du ticket : filtrage
  dans le navigateur, la liste des objets y est déjà entière).

Pour que la valeur s'affiche comme dans les grilles de propriétés (badges, icônes,
culture), chaque propriété porte son schéma (celui du premier type qui la déclare) et
l'affichage réglé (`affichage` du premier type qui en règle un) ; les icônes employées
sont rendues à part.

**Les labels** (ticket 16802124) : pour chaque objet, le label des valeurs qu'il donne
aux propriétés liées à un référentiel qui a un `x-label`. L'écran l'affiche (colonnes,
vignettes) à la place de la valeur, qui reste celle que l'on filtre et trie.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.referentiel_links import linked_value, read_links
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.property_display import DISPLAY_KEY

TEXT, NUMBER, DATE, BOOLEAN, LIST = "text", "number", "date", "boolean", "list"
_DATE_FORMATS = {"date", "date-time"}


def property_kind(schema: dict[str, Any]) -> tuple[str, bool, list[Any] | None]:
    """(genre, tableau ?, valeurs de l'énumération) d'une propriété de schéma."""
    array = schema.get("type") == "array" and isinstance(schema.get("items"), dict)
    item: dict[str, Any] = schema["items"] if array else schema
    enum = item.get("enum")
    if isinstance(enum, list):
        return LIST, array, list(enum)
    kind = item.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    if kind in ("integer", "number"):
        return NUMBER, array, None
    if kind == "boolean":
        return BOOLEAN, array, None
    if kind == "string" and item.get("format") in _DATE_FORMATS:
        return DATE, array, None
    return TEXT, array, None


def _linked(root: Path, slug: str) -> set[str]:
    """Les propriétés du type contraintes sur un référentiel."""
    try:
        return {prop for link in read_links(root, slug) for prop in link.properties}
    except CartographieError:
        return set()


def object_columns(root: Path, space: Cartographie) -> dict[str, Any]:
    cat = catalog()
    found: dict[str, dict[str, Any]] = {}
    icons: dict[str, Any] = {}
    for slug in sorted(space.types):
        linked = _linked(root, slug)
        settings = space.effective_settings(slug)
        icons.update(space.display_icons(slug))
        for name, schema in space.type_properties(slug, cat).items():
            # Un nom qui n'est pas un texte (`2026:`, `true:` lus par YAML comme un nombre
            # ou un booléen) n'est pas une colonne : le tri des colonnes levait sur lui,
            # et la vue Objets répondait 500 pour tout l'espace (défaut D17 de la campagne
            # du 24/12/2026). La validation le signale déjà (`property_name_invalid`).
            if not isinstance(name, str) or not isinstance(schema, dict):
                continue
            kind, array, enum = property_kind(schema)
            if name in linked and kind == TEXT:
                kind = LIST
            entry = found.setdefault(
                name,
                {
                    "name": name,
                    "title": "",
                    "kind": kind,
                    "array": array,
                    "enum": enum,
                    "types": [],
                    "schema": schema,
                    "display": None,
                },
            )
            shown = settings.get(name, {}).get(DISPLAY_KEY)
            if entry["display"] is None and isinstance(shown, dict):
                entry["display"] = shown
            entry["types"].append(slug)
            entry["title"] = entry["title"] or str(schema.get("title") or "")
            # Deux genres différents pour un même nom : le texte, qui accepte tout.
            if entry["kind"] != kind:
                entry["kind"], entry["enum"] = TEXT, None
            elif entry["enum"] is not None and enum is not None:
                # Ticket ed94d38e : la colonne est commune aux types listés, son filtre
                # « est parmi » propose donc l'union de leurs valeurs (ordre des types,
                # puis de chaque énumération), pas celles du premier type seul. Une
                # liste sans `enum` (référentiel lié) n'est pas touchée.
                entry["enum"] += [v for v in enum if v not in entry["enum"]]
            entry["array"] = entry["array"] or array
    values: dict[str, dict[str, Any]] = {}
    for ref, (_path, obj) in space.objects.items():
        kept = {k: v for k, v in obj.properties.items() if k in found and v not in (None, "", [])}
        if kept:
            values[ref] = kept
    properties = sorted(
        found.values(), key=lambda p: ((p["title"] or p["name"]).casefold(), p["name"])
    )
    for p in properties:
        p["title"] = p["title"] or p["name"]
    return {
        "properties": properties,
        "values": values,
        "icons": icons,
        "labels": object_labels(space),
    }


def object_labels(space: Cartographie) -> dict[str, dict[str, str]]:
    """Par objet, propriété liée → label de la valeur désignée (ticket 16802124).
    Absent : pas de label (référentiel sans `x-label`, label vide, valeur absente du
    référentiel) ; l'écran montre alors la valeur, comme avant.

    Les labels viennent de `space.referentiels`, que `read_cartographie` a déjà lus pour
    vérifier les liens : aucune lecture de plus d'un référentiel à chaque affichage
    (condition d'arrêt du ticket).

    Clé composée : le label désigne la valeur entière, il est donné à chacune des
    propriétés du lien (une colonne par propriété) ; choix fait seul, à confirmer."""
    out: dict[str, dict[str, str]] = {}
    for ref, (_path, obj) in space.objects.items():
        labels = linked_labels(space, obj)
        if labels:
            out[ref] = labels
    return out


def linked_labels(space: Cartographie, obj: CartoObject) -> dict[str, str]:
    """Propriété liée → label de la valeur désignée, pour un objet (voir `object_labels`).
    Sert aussi aux propriétés d'une relation écrites dans une fiche (ticket 6991e1d8), sans
    relire de référentiel."""
    out: dict[str, str] = {}
    for link in space.links.get(obj.type, []):
        info = space.referentiels.get(link.referentiel)
        if info is None or not info.labels:
            continue
        value = linked_value(obj.properties, link, info.key)
        text = info.labels.get(value) if value is not None else None
        if text is not None:
            out.update(dict.fromkeys(link.properties, text))
    return out
