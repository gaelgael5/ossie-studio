"""Le modèle des définitions : les propriétés ajoutées à tout le glossaire, éditées dans
la page Réglages (ticket docflow 9e8b6b9c, epic « Définitions d'entreprise » b4ec4298).

Décisions de Gael (15/12/2026) :

- un seul modèle pour toutes les définitions, jamais un par domaine ;
- le même système que les modèles des référentiels et les types de la cartographie : un
  JSON Schema (`definitions/_modele/definition.schema.yaml`) et ses réglages par propriété
  dans le fichier d'extension à côté (`schema_extend`), jamais dans le schéma ;
- écrit dans le brouillon et publié avec le reste (règle « Git source de vérité »),
  jamais en base ;
- les mêmes garde-fous que les types de la cartographie : un nom de propriété égal à un
  champ fixe est refusé, retirer une propriété renseignée est refusé en nommant les
  définitions, renommer une propriété fait suivre les valeurs et les réglages ;
- « Retirer aussi les valeurs », comme sur les types de la cartographie (ticket 193337c5) :
  confirmé à l'écran, le retrait emporte les valeurs dans la même écriture.

Seul ce que l'enregistrement introduit est refusé : une valeur déjà non conforme, écrite
à la main, est signalée par la validation avant publication sans bloquer l'enregistrement
du modèle (même règle que les contrôles des propriétés, `property_controls`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from ossie_studio.definitions.format import (
    Definition,
    Glossary,
    dump_definition,
    read_definitions,
)
from ossie_studio.definitions.values import (
    MODEL_PATH,
    ModelUnreadable,
    model_properties,
    model_required,
    read_model,
    value_problems,
)
from ossie_studio.referentiels.model import check_property, dump_model, property_keyword_problems
from ossie_studio.referentiels.repo import settings_after
from ossie_studio.schema_extend import (
    ExtendUnreadable,
    extend_path_of,
    property_renames,
    property_settings,
    read_extend,
    write_property_settings,
)
from ossie_studio.tree_guard import plain_path

EXTEND_PATH = extend_path_of(MODEL_PATH)

# Les champs fixes d'une définition, tels que son fichier les écrit (`format.Definition`).
# Gael, 15/12/2026 : « un nom de propriété égal à un champ fixe est refusé » — les valeurs
# sont rangées à part (`proprietes`) et ne pourraient rien écraser, mais deux « terme » sur
# la même fiche seraient illisibles. `langue` : l'ancienne clé de la culture, encore lue.
FIXED_FIELDS = (
    "cle",
    "terme",
    "definition",
    "exemple",
    "synonymes",
    "culture",
    "langue",
    "pluriels",
    "domaine",
    "responsable",
    "objets",
    "datasets",
    "champs",
    "cultures",
    "proprietes",
)
# Ce que le fichier du modèle garde : le reste serait perdu, il est refusé.
_MODEL_KEYS = frozenset({"$schema", "title", "description", "type", "properties", "required"})
# La règle des noms de propriété des types de la cartographie, reprise telle quelle.
_PROPERTY_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
EMPTY_MODEL: dict[str, Any] = {"type": "object", "properties": {}}

UNREADABLE = "definitions_model_unreadable"
INVALID = "definitions_model_invalid"
NAME_INVALID = "definitions_model_property_name_invalid"
RESERVED = "definitions_model_property_reserved"
PROPERTY_INVALID = "definitions_model_property_invalid"
IN_USE = "definitions_model_property_in_use"
BREAKS = "definitions_model_breaks_definitions"


class ModelError(Exception):
    """Un enregistrement du modèle refusé : un code stable et ses arguments ; rien n'a
    été écrit."""

    def __init__(self, code: str, *, status: int = 422, **args: object) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.args_dict = args


def _read(root: Path) -> dict[str, Any] | None:
    try:
        return read_model(root)
    except ModelUnreadable as exc:
        raise ModelError(UNREADABLE, detail=exc.detail) from None


def read_settings(root: Path) -> dict[str, dict[str, Any]]:
    """Les réglages par propriété du modèle (section `proprietes` de son extension)."""
    try:
        return property_settings(read_extend(root, MODEL_PATH))
    except ExtendUnreadable as exc:
        raise ModelError(UNREADABLE, detail=exc.detail) from None


def shape_problems(model: Mapping[str, Any]) -> list[tuple[str, dict[str, object]]]:
    """Ce qui ne va pas dans la forme du modèle, dans l'ordre (code, arguments)."""
    unsupported = sorted(set(model) - _MODEL_KEYS)
    if unsupported:
        return [(INVALID, {"keys": unsupported})]
    raw_props, raw_required = model.get("properties", {}), model.get("required", [])
    if model.get("type", "object") != "object" or not isinstance(raw_props, dict):
        return [(INVALID, {"keys": ["properties"]})]
    if not isinstance(raw_required, list):
        return [(INVALID, {"keys": ["required"]})]
    out: list[tuple[str, dict[str, object]]] = []
    for name, schema in raw_props.items():
        if not _PROPERTY_NAME.fullmatch(str(name)):
            out.append((NAME_INVALID, {"property": str(name)}))
        elif name in FIXED_FIELDS:
            out.append((RESERVED, {"property": str(name)}))
        out.extend(
            (PROPERTY_INVALID, {"property": p.path, "detail": p.code})
            for p in check_property(schema, str(name))
        )
    unknown = [str(r) for r in raw_required if r not in raw_props]
    if unknown:
        out.append((INVALID, {"keys": ["required"], "properties": unknown}))
    return out


def keyword_problems(model: Mapping[str, Any]) -> list[tuple[str, dict[str, object]]]:
    """Les problèmes des mots-clés des propriétés (faille H5 : hors liste blanche, `$ref`,
    motif hors RE2, valeur hors du méta-schéma), dans l'ordre (code, arguments). Sans effet
    à la validation des définitions, ils ne refusent que l'enregistrement du modèle ; la
    publication les signale sans bloquer."""
    raw_props = model.get("properties", {})
    if not isinstance(raw_props, dict):
        return []
    return [
        (PROPERTY_INVALID, {"property": p.path, "detail": p.code})
        for name, schema in raw_props.items()
        for p in property_keyword_problems(schema, str(name))
    ]


def _usage(glossary: Glossary, names: list[str]) -> dict[str, list[Definition]]:
    """Par propriété, les définitions qui la renseignent (valeurs vides non comptées)."""
    return {n: [d for d in glossary.definitions if n in d.properties] for n in names}


def model_detail(root: Path) -> dict[str, Any]:
    """Ce que montre la section « Définitions » des Réglages : le modèle (vide s'il n'y
    en a pas), son YAML, ses réglages, et combien de définitions renseignent chaque
    propriété (l'écran prévient avant de retirer). `usage_terms` : leurs termes, que la
    confirmation de « Retirer aussi les valeurs » nomme (ticket 193337c5)."""
    model = _read(root)
    document = model if model is not None else EMPTY_MODEL
    names = list(model_properties(document))
    usage = _usage(read_definitions(root), names)
    return {
        "path": MODEL_PATH,
        "extend_path": EXTEND_PATH,
        "document": document,
        "yaml": dump_model(document),
        "proprietes": read_settings(root),
        "usage": {n: len(found) for n, found in usage.items()},
        "usage_terms": {n: [d.term for d in found] for n, found in usage.items()},
        "fixed": list(FIXED_FIELDS),
    }


def _terms(definitions: list[Definition]) -> str:
    return ", ".join(d.term for d in definitions)


def _refuse_removed_in_use(glossary: Glossary, removed: list[str]) -> None:
    """Critère du ticket 9e8b6b9c : retirer une propriété renseignée dans des définitions
    est refusé en les nommant, sauf demande explicite (`drop_removed`) : jamais de perte
    silencieuse."""
    for name, found in _usage(glossary, removed).items():
        if found:
            raise ModelError(
                IN_USE,
                status=409,
                property=name,
                definitions=_terms(found),
                keys=[d.key for d in found],
            )


def _renamed(
    definition: Definition, renames: Mapping[str, str], removed: frozenset[str] = frozenset()
) -> Definition:
    values = {renames.get(k, k): v for k, v in definition.properties.items() if k not in removed}
    return replace(definition, properties=values)


def _refuse_broken(
    glossary: Glossary,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    renames: Mapping[str, str],
    removed: frozenset[str],
) -> None:
    """Refuse un modèle qui rend des définitions non conformes (propriété devenue
    obligatoire, type changé…), en nommant la première ; un problème qui existait déjà
    avant l'enregistrement, sous le nom d'après, ne compte pas."""
    for definition in glossary.definitions:
        old = {
            (p.code, renames.get(p.property, p.property))
            for p in value_problems(before, definition.properties)
        }
        new = [
            p
            for p in value_problems(after, _renamed(definition, renames, removed).properties)
            if (p.code, p.property) not in old
        ]
        if new:
            raise ModelError(
                BREAKS,
                status=409,
                definitions=definition.term,
                key=definition.key,
                property=new[0].property,
                reason=new[0].code,
            )


def _document(model: Mapping[str, Any]) -> dict[str, Any] | None:
    """Le fichier du modèle à écrire ; None : aucune propriété, pas de fichier (un espace
    qui n'ajoute rien n'a pas de modèle)."""
    if not model_properties(model) and not model_required(model):
        return None
    order = ("$schema", "title", "description", "type", "properties", "required")
    out = {k: model[k] for k in order if k in model and k != "required"}
    out["type"] = "object"
    if model_required(model):
        out["required"] = model_required(model)
    return {k: out[k] for k in order if k in out}


def save_model(
    root: Path,
    model: Mapping[str, Any],
    sent: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    drop_removed: bool = False,
) -> None:
    """Enregistre le modèle et ses réglages dans le brouillon. `sent` : les réglages par
    propriété envoyés par l'écran ; None garde ceux du fichier (qui suivent renommages
    et retraits). Les valeurs d'une propriété renommée suivent, dans le même commit ;
    celles d'une propriété retirée partent avec elle si `drop_removed`."""
    problems = shape_problems(model) + keyword_problems(model)
    if problems:
        code, args = problems[0]
        refused = ModelError(code)
        refused.args_dict.update(args)
        raise refused
    current = _read(root) or EMPTY_MODEL
    old, new = model_properties(current), model_properties(model)
    renames = property_renames(old, new)
    glossary = read_definitions(root)
    gone = [n for n in old if n not in new and n not in renames]
    # Ticket 193337c5 (Gael, 15/12/2026 : « oui » au geste « Retirer aussi les valeurs » des
    # types de la cartographie, bug dbbb3d31) : sur demande, confirmée à l'écran, les valeurs
    # d'une propriété retirée partent des définitions dans la même écriture que le modèle ;
    # sans elle, le refus reste (un agent ne perd jamais de valeurs sans l'avoir demandé).
    # Un renommage n'est jamais un retrait : ses valeurs suivent.
    removed = frozenset(gone) if drop_removed else frozenset()
    if not drop_removed:
        _refuse_removed_in_use(glossary, gone)
    _refuse_broken(glossary, current, model, renames, removed)
    # Les mêmes règles de réglages que le modèle d'un référentiel (contrôle, unité, aide,
    # condition, affichage par valeur), refusées avant toute écriture.
    settings = settings_after(root, read_settings(root), current, model, sent)
    target = plain_path(root, root / MODEL_PATH)
    document = _document(model)
    if document is None:
        target.unlink(missing_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(dump_model(document), encoding="utf-8")
    if settings != read_settings(root):
        write_property_settings(root, MODEL_PATH, settings)
    for definition in glossary.definitions:
        if any(k in renames or k in removed for k in definition.properties):
            path = plain_path(root, root / glossary.paths[definition.key])
            changed = _renamed(definition, renames, removed)
            path.write_text(dump_definition(changed), encoding="utf-8")
