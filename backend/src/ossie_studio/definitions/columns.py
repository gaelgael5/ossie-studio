"""Colonnes et filtres de la liste du glossaire (ticket docflow ab5251cb, epic « Définitions
d'entreprise » b4ec4298).

Gael, 15/12/2026 : les propriétés ajoutées aux définitions (ticket 9e8b6b9c) doivent
apparaître sur la fiche **et dans la liste du glossaire**. Le ticket demande de suivre le
fonctionnement de la liste des objets de la cartographie plutôt qu'un mécanisme nouveau :
la réponse a donc la forme de `cartographie.object_columns` (mêmes genres, mêmes clés), et
l'écran reprend ses fenêtres « Colonnes » et « Filtres » ; filtre et tri se font dans le
navigateur, comme pour les objets (la liste du glossaire y est déjà entière).

- **les propriétés** : celles du modèle des définitions, dans l'ordre du modèle ; `types`
  reste vide (un seul modèle pour tout le glossaire, il n'y a pas de type à nommer) ;
- **les valeurs** : par clé de définition, ses valeurs non vides de ces propriétés. Une
  valeur d'une propriété retirée du modèle (fichier écrit à la main) n'est pas rendue :
  elle n'a pas de colonne.

Un modèle illisible ne casse pas la liste : aucune propriété, et la validation avant
publication le signale déjà (`definitions.rules`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.cartographie.object_columns import property_kind
from ossie_studio.definitions.format import read_definitions
from ossie_studio.definitions.values import (
    MODEL_PATH,
    ModelUnreadable,
    model_properties,
    read_model,
)
from ossie_studio.property_display import DISPLAY_KEY
from ossie_studio.schema_extend import ExtendUnreadable, property_settings, read_extend


def _settings(root: Path) -> dict[str, dict[str, Any]]:
    try:
        return property_settings(read_extend(root, MODEL_PATH))
    except ExtendUnreadable:
        # Sans réglages, les valeurs s'affichent brutes : mieux qu'une liste en erreur.
        return {}


def definition_columns(root: Path) -> dict[str, Any]:
    try:
        model = read_model(root)
    except ModelUnreadable:
        return {"properties": [], "values": {}}
    settings = _settings(root)
    properties: list[dict[str, Any]] = []
    for name, schema in model_properties(model).items():
        if not isinstance(schema, dict):
            continue
        kind, array, enum = property_kind(schema)
        shown = settings.get(name, {}).get(DISPLAY_KEY)
        properties.append(
            {
                "name": name,
                "title": str(schema.get("title") or "") or name,
                "kind": kind,
                "array": array,
                "enum": enum,
                "types": [],
                "schema": schema,
                "display": shown if isinstance(shown, dict) else None,
            }
        )
    names = {p["name"] for p in properties}
    values: dict[str, dict[str, Any]] = {}
    if names:
        for definition in read_definitions(root).definitions:
            kept = {
                k: v
                for k, v in definition.properties.items()
                if k in names and v not in (None, "", [])
            }
            if kept:
                values[definition.key] = kept
    return {"properties": properties, "values": values}
