"""Voie org : la description d'un objet rendue par l'API Salesforce (`describe`)
traduite dans la représentation commune (`salesforce_format.SfObject`).

Ce module ne fait **aucun appel** : il reçoit des réponses déjà lues (par
l'extracteur d'org) et ne connaît que le vocabulaire de l'API. Ce que `describe`
ne dit pas — descriptions, nom de la relation enfant, valeurs de picklist par
record type — arrive par `DescribeExtras`, lu ailleurs (Tooling API, description
des objets parents).

Table des types : Conventions des schémas Salesforce (docflow ossie-studio, Documentation).
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.parsers.salesforce_format import (
    LENGTH_TYPES,
    ON_DELETE_CASCADE,
    ON_DELETE_RESTRICT,
    ON_DELETE_SET_NULL,
    PICKLIST_TYPES,
    RELATION_TYPES,
    TEXTAREA_LENGTH,
    SfField,
    SfObject,
    SfRecordType,
    SfValue,
    clean_text,
    record_type_picklists,
)

# Type de l'API → type normalisé, quand il ne dépend de rien d'autre.
_DIRECT_TYPES: dict[str, str] = {
    "id": "id",
    "boolean": "checkbox",
    "int": "integer",
    "long": "long",
    "double": "number",
    "currency": "currency",
    "percent": "percent",
    "date": "date",
    "datetime": "datetime",
    "time": "time",
    "email": "email",
    "phone": "phone",
    "url": "url",
    "picklist": "picklist",
    "multipicklist": "multipicklist",
    "combobox": "combobox",
    "encryptedstring": "encrypted-text",
    "location": "geolocation",
    "address": "address",
    "base64": "base64",
    "anyType": "anytype",
    "complexvalue": "complex",
    "json": "complex",
}


@dataclass
class DescribeExtras:
    """Ce que `describe` ne porte pas, pour un objet :

    - `description` : description de l'objet ;
    - `field_descriptions` : nom d'API du champ → description ;
    - `child_names` : nom d'API du champ de relation → nom de la relation enfant
      (lu dans `childRelationships` de l'objet parent) ;
    - `record_types` : nom d'API du record type → sa métadonnée (`picklistValues`).
    """

    description: str = ""
    field_descriptions: Mapping[str, str] = field(default_factory=dict)
    child_names: Mapping[str, str] = field(default_factory=dict)
    record_types: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)


def child_relationship_names(describes: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], str]:
    """(objet enfant, champ) → nom de la relation enfant, lu dans la description
    de chaque parent. Une relation polymorphe porte le même nom chez tous ses
    parents ; s'ils diffèrent, le premier parent par ordre de nom l'emporte."""
    names: dict[tuple[str, str], str] = {}
    for describe in sorted(describes, key=lambda d: str(d.get("name") or "")):
        for relation in describe.get("childRelationships") or []:
            child, column = relation.get("childSObject"), relation.get("field")
            name = relation.get("relationshipName")
            if child and column and name:
                names.setdefault((str(child), str(column)), str(name))
    return names


def api_type(described: Mapping[str, Any]) -> tuple[str, str]:
    """(type normalisé, type d'origine s'il est inconnu) d'un champ décrit par l'API."""
    raw = str(described.get("type") or "")
    extra = str(described.get("extraTypeInfo") or "").lower()
    # Récapitulatif de cumul : champ personnalisé calculé sans formule.
    if (
        described.get("custom")
        and described.get("calculated")
        and not described.get("calculatedFormula")
    ):
        return "summary", ""
    if raw == "string":
        return ("autonumber" if described.get("autoNumber") else "text"), ""
    if raw == "textarea":
        if extra == "richtextarea":
            return "rich-textarea", ""
        length = int(described.get("length") or 0)
        return ("textarea" if length <= TEXTAREA_LENGTH else "long-textarea"), ""
    if raw == "reference":
        if extra == "externallookup":
            return "external-lookup", ""
        if extra == "indirectlookup":
            return "indirect-lookup", ""
        if described.get("relationshipOrder") is not None:
            return "master-detail", ""
        return "lookup", ""
    if raw in _DIRECT_TYPES:
        return _DIRECT_TYPES[raw], ""
    return "other", raw


def _default(described: Mapping[str, Any]) -> str | None:
    formula = described.get("defaultValueFormula")
    if formula not in (None, ""):
        return clean_text(formula)
    value = described.get("defaultValue")
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return clean_text(value)


def _on_delete(described: Mapping[str, Any]) -> str:
    if described.get("cascadeDelete"):
        return ON_DELETE_CASCADE
    if described.get("restrictedDelete"):
        return ON_DELETE_RESTRICT
    return ON_DELETE_SET_NULL if described.get("custom") else ""


def decode_valid_for(valid_for: Any, controlling: list[str]) -> list[str]:
    """Valeurs du champ de contrôle pour lesquelles une valeur dépendante est
    proposée. `validFor` est un champ de bits en base64 : le bit de rang `i`
    (poids fort d'abord dans chaque octet) vaut pour la `i`-ième valeur du champ
    de contrôle."""
    if not isinstance(valid_for, str) or not valid_for:
        return []
    try:
        bits = base64.b64decode(valid_for)
    except (binascii.Error, ValueError):
        return []
    allowed: list[str] = []
    for index, value in enumerate(controlling):
        byte = index >> 3
        if byte < len(bits) and bits[byte] & (0x80 >> (index & 7)):
            allowed.append(value)
    return allowed


def _controlling_values(controller: Mapping[str, Any] | None) -> list[str] | None:
    """Les valeurs du champ de contrôle, dans l'ordre des bits de `validFor` :
    ses valeurs de picklist, ou `false` puis `true` pour une case à cocher."""
    if controller is None:
        return None
    if controller.get("type") == "boolean":
        return ["false", "true"]
    return [str(v.get("value")) for v in controller.get("picklistValues") or []]


def _values(
    described: Mapping[str, Any], controller: Mapping[str, Any] | None
) -> list[SfValue] | None:
    entries = described.get("picklistValues")
    if not isinstance(entries, list):
        return None
    controlling = _controlling_values(controller) if described.get("controllerName") else None
    values: list[SfValue] = []
    for entry in entries:
        value = str(entry.get("value") if entry.get("value") is not None else "")
        values.append(
            SfValue(
                value=value,
                label=clean_text(entry.get("label")) or value,
                active=bool(entry.get("active", True)),
                default=bool(entry.get("defaultValue")),
                controlling=(
                    None
                    if controlling is None
                    else decode_valid_for(entry.get("validFor"), controlling)
                ),
            )
        )
    return values


def field_from_describe(
    described: Mapping[str, Any],
    *,
    controller: Mapping[str, Any] | None = None,
    description: str = "",
    child_name: str = "",
) -> SfField:
    """Un champ décrit par l'API, dans le vocabulaire normalisé. `controller` :
    la description du champ de contrôle d'une picklist dépendante."""
    kind, raw_type = api_type(described)
    name = str(described.get("name") or "")
    formula = described.get("calculatedFormula") if described.get("calculated") else None
    item = SfField(
        name=name,
        type=kind,
        raw_type=raw_type,
        label=clean_text(described.get("label")),
        description=clean_text(description),
        help_text=clean_text(described.get("inlineHelpText")),
        # « Obligatoire » : une valeur doit être fournie à la création (ni
        # facultative, ni remplie par l'org).
        required=described.get("nillable") is False and not described.get("defaultedOnCreate"),
        unique=bool(described.get("unique")),
        external_id=bool(described.get("externalId")),
        formula=clean_text(formula) if formula else None,
        name_field=bool(described.get("nameField")),
        compound_field=str(described.get("compoundFieldName") or ""),
    )
    if kind == "textarea":
        item.length = TEXTAREA_LENGTH
    elif kind in LENGTH_TYPES:
        item.length = int(described.get("length") or 0) or None
    if described.get("precision") is not None and kind in ("number", "currency", "percent"):
        item.precision = int(described.get("precision") or 0)
        item.scale = int(described.get("scale") or 0)
    if item.formula is None and kind not in PICKLIST_TYPES and kind != "summary":
        item.default = _default(described)
    if kind in RELATION_TYPES:
        item.targets = [str(target) for target in described.get("referenceTo") or []]
        item.relationship_name = child_name
        item.on_delete = _on_delete(described)
    if kind in PICKLIST_TYPES:
        item.values = _values(described, controller)
        item.restricted = bool(described.get("restrictedPicklist"))
        item.controlling_field = str(described.get("controllerName") or "")
    return item


def _record_types(describe: Mapping[str, Any], extras: DescribeExtras) -> list[SfRecordType]:
    record_types: list[SfRecordType] = []
    for info in describe.get("recordTypeInfos") or []:
        # Le record type « Principal » n'en est pas un : c'est l'absence de record type.
        if info.get("master") or not info.get("developerName"):
            continue
        name = str(info["developerName"])
        picklists, defaults = record_type_picklists(extras.record_types.get(name) or {})
        record_types.append(
            SfRecordType(
                name=name,
                label=clean_text(info.get("name")),
                active=bool(info.get("active", True)),
                picklists=picklists,
                defaults=defaults,
            )
        )
    return record_types


def object_from_describe(
    describe: Mapping[str, Any], extras: DescribeExtras | None = None
) -> SfObject:
    """Un objet décrit par l'API (`describe` complet), normalisé."""
    extras = extras or DescribeExtras()
    described = [f for f in describe.get("fields") or [] if isinstance(f, Mapping)]
    by_name = {str(f.get("name") or ""): f for f in described}
    fields = [
        field_from_describe(
            item,
            controller=by_name.get(str(item.get("controllerName") or "")),
            description=extras.field_descriptions.get(str(item.get("name") or ""), ""),
            child_name=extras.child_names.get(str(item.get("name") or ""), ""),
        )
        for item in described
    ]
    return SfObject(
        name=str(describe.get("name") or ""),
        label=clean_text(describe.get("label")),
        description=clean_text(extras.description),
        fields=fields,
        record_types=_record_types(describe, extras),
    )
