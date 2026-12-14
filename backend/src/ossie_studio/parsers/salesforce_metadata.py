"""Voie dépôt : les métadonnées XML d'un objet au format source SFDX
(`*.object-meta.xml`, `*.field-meta.xml`, `*.recordType-meta.xml`,
`*.globalValueSet-meta.xml`) traduites dans la représentation commune
(`salesforce_format.SfObject`).

Ce module ne lit aucun dépôt : il reçoit le contenu des fichiers (le parseur
SFDX les rassemble) et ne connaît que le vocabulaire du XML de métadonnées.
Lecture XML sûre (`defusedxml` : ni entité, ni DTD).

Table des types : Conventions des schémas Salesforce (docflow ossie-studio, Documentation).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET

from ossie_studio.parsers.salesforce_format import (
    NAME_FIELD_LENGTH,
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
    is_custom_name,
    record_type_picklists,
)

# `<type>` du XML → type normalisé.
METADATA_TYPES: dict[str, str] = {
    "AutoNumber": "autonumber",
    "Text": "text",
    "TextArea": "textarea",
    "LongTextArea": "long-textarea",
    "Html": "rich-textarea",
    "EncryptedText": "encrypted-text",
    "Email": "email",
    "Phone": "phone",
    "Url": "url",
    "Picklist": "picklist",
    "MultiselectPicklist": "multipicklist",
    "Checkbox": "checkbox",
    "Number": "number",
    "Currency": "currency",
    "Percent": "percent",
    "Date": "date",
    "DateTime": "datetime",
    "Time": "time",
    "Lookup": "lookup",
    "Hierarchy": "lookup",
    "MasterDetail": "master-detail",
    "ExternalLookup": "external-lookup",
    "IndirectLookup": "indirect-lookup",
    "MetadataRelationship": "metadata-relationship",
    "Location": "geolocation",
    "Address": "address",
    "Summary": "summary",
}

_DELETE_CONSTRAINTS = {
    "cascade": ON_DELETE_CASCADE,
    "restrict": ON_DELETE_RESTRICT,
    "setnull": ON_DELETE_SET_NULL,
}
# Valeurs d'une case à cocher de contrôle, telles que le XML les écrit.
_CHECKBOX_VALUES = {"checked": "true", "unchecked": "false"}


class MetadataError(Exception):
    """Métadonnée illisible ou incohérente, portée par un code stable
    (`xml_invalid`, `global_value_set_missing`) et une précision."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _to_mapping(element: Element) -> Any:
    children = list(element)
    if not children:
        return element.text or ""
    out: dict[str, Any] = {}
    for child in children:
        key, value = _local(child.tag), _to_mapping(child)
        if key in out:
            if not isinstance(out[key], list):
                out[key] = [out[key]]
            out[key].append(value)
        else:
            out[key] = value
    return out


def parse_metadata_xml(data: bytes) -> tuple[str, dict[str, Any]]:
    """(nom de la racine, contenu) d'un fichier de métadonnées. Un élément répété
    devient une liste ; une feuille, son texte. Lève MetadataError(`xml_invalid`)."""
    try:
        root = SafeET.fromstring(data)
    except (ParseError, DefusedXmlException, ValueError) as exc:
        raise MetadataError("xml_invalid", str(exc)) from None
    content = _to_mapping(root)
    return _local(root.tag), content if isinstance(content, dict) else {}


def _many(meta: Mapping[str, Any], key: str) -> list[Any]:
    value = meta.get(key)
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


def _text(meta: Mapping[str, Any], key: str) -> str:
    value = meta.get(key)
    return clean_text(value) if isinstance(value, str) else ""


def _flag(meta: Mapping[str, Any], key: str) -> bool:
    return _text(meta, key).lower() == "true"


def _number(meta: Mapping[str, Any], key: str) -> int | None:
    text = _text(meta, key)
    try:
        return int(text)
    except ValueError:
        return None


def _custom_values(entries: list[Any], *, alphabetical: bool) -> list[SfValue]:
    values: list[SfValue] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        name = _text(entry, "fullName")
        values.append(
            SfValue(
                value=name,
                label=_text(entry, "label") or name,
                active=_text(entry, "isActive").lower() != "false",
                default=_flag(entry, "default"),
            )
        )
    if alphabetical:
        values.sort(key=lambda v: (v.label.casefold(), v.value))
    return values


def _value_set(
    meta: Mapping[str, Any],
    global_value_sets: Mapping[str, Mapping[str, Any]],
    controller_type: str,
) -> tuple[list[SfValue] | None, bool, str]:
    """(valeurs, restreinte, champ de contrôle) d'une picklist. Sans `valueSet`
    (picklist standard, dont les valeurs sont dans un jeu de valeurs standard que
    le dépôt range ailleurs), les valeurs sont inconnues : None."""
    value_set = meta.get("valueSet")
    if not isinstance(value_set, Mapping):
        return None, False, ""
    shared = _text(value_set, "valueSetName")
    if shared:
        if shared not in global_value_sets:
            raise MetadataError("global_value_set_missing", shared)
        definition: Mapping[str, Any] = global_value_sets[shared]
        values = _custom_values(
            _many(definition, "customValue"), alphabetical=_flag(definition, "sorted")
        )
    else:
        inline = value_set.get("valueSetDefinition")
        definition = inline if isinstance(inline, Mapping) else {}
        values = _custom_values(
            _many(definition, "value"), alphabetical=_flag(definition, "sorted")
        )
    controlling_field = _text(value_set, "controllingField")
    if controlling_field:
        allowed: dict[str, list[str]] = {}
        for setting in _many(value_set, "valueSettings"):
            if not isinstance(setting, Mapping):
                continue
            for raw in _many(setting, "controllingFieldValue"):
                controlling = clean_text(raw)
                if controller_type == "checkbox":
                    controlling = _CHECKBOX_VALUES.get(controlling.lower(), controlling)
                allowed.setdefault(_text(setting, "valueName"), []).append(controlling)
        for value in values:
            value.controlling = allowed.get(value.value, [])
    return values, _flag(value_set, "restricted"), controlling_field


def metadata_type(meta: Mapping[str, Any]) -> tuple[str, str]:
    """(type normalisé, type d'origine s'il est inconnu) d'un champ du XML ; type
    normalisé vide si le fichier ne déclare pas de type (réglage d'un champ
    standard : suivi d'historique… — ce n'est pas une définition de champ)."""
    raw = _text(meta, "type")
    if not raw:
        return "", ""
    kind = METADATA_TYPES.get(raw)
    return (kind, "") if kind else ("other", raw)


def field_from_metadata(
    meta: Mapping[str, Any],
    *,
    object_name: str,
    name: str = "",
    global_value_sets: Mapping[str, Mapping[str, Any]] | None = None,
    controller_type: str = "",
) -> SfField | None:
    """Un champ du XML (`CustomField`), dans le vocabulaire normalisé ; None si le
    fichier ne définit pas de champ (pas de `<type>`). `controller_type` : type
    normalisé du champ de contrôle d'une picklist dépendante, s'il est connu.
    Lève MetadataError(`global_value_set_missing`)."""
    kind, raw_type = metadata_type(meta)
    if not kind:
        return None
    field_name = _text(meta, "fullName") or name
    formula = _text(meta, "formula") if "formula" in meta else None
    item = SfField(
        name=field_name,
        type=kind,
        raw_type=raw_type,
        label=_text(meta, "label"),
        description=_text(meta, "description"),
        help_text=_text(meta, "inlineHelpText"),
        required=_flag(meta, "required") or kind == "master-detail",
        unique=_flag(meta, "unique"),
        external_id=_flag(meta, "externalId"),
        formula=formula or None,
    )
    if kind == "textarea":
        item.length = TEXTAREA_LENGTH
    else:
        item.length = _number(meta, "length")
    if kind in ("number", "currency", "percent"):
        item.precision = _number(meta, "precision")
        item.scale = _number(meta, "scale") or 0
    if item.formula is None and kind not in PICKLIST_TYPES and kind != "summary":
        item.default = _text(meta, "defaultValue") if "defaultValue" in meta else None
    if kind in RELATION_TYPES:
        target = _text(meta, "referenceTo")
        # Une relation hiérarchique vise l'objet qui la porte.
        if not target and _text(meta, "type") == "Hierarchy":
            target = object_name
        item.targets = [target] if target else []
        relationship = _text(meta, "relationshipName")
        if relationship and is_custom_name(field_name) and not relationship.endswith("__r"):
            relationship = f"{relationship}__r"
        item.relationship_name = relationship
        if kind == "master-detail":
            item.on_delete = ON_DELETE_CASCADE
        elif kind != "metadata-relationship":
            constraint = _text(meta, "deleteConstraint").lower()
            item.on_delete = _DELETE_CONSTRAINTS.get(constraint, ON_DELETE_SET_NULL)
    if kind in PICKLIST_TYPES:
        item.values, item.restricted, item.controlling_field = _value_set(
            meta, global_value_sets or {}, controller_type
        )
    return item


def _name_field(meta: Mapping[str, Any]) -> SfField | None:
    """Le champ nom d'un objet personnalisé (`<nameField>` de l'objet) : champ
    `Name`, texte de 80 caractères ou numéro automatique."""
    declared = meta.get("nameField")
    if not isinstance(declared, Mapping):
        return None
    kind = METADATA_TYPES.get(_text(declared, "type"), "text")
    return SfField(
        name="Name",
        type=kind,
        label=_text(declared, "label"),
        length=NAME_FIELD_LENGTH if kind == "text" else None,
        name_field=True,
    )


def record_type_from_metadata(meta: Mapping[str, Any], *, name: str = "") -> SfRecordType:
    """Un record type du XML (`RecordType`)."""
    picklists, defaults = record_type_picklists(meta)
    return SfRecordType(
        name=_text(meta, "fullName") or name,
        label=_text(meta, "label"),
        active=_text(meta, "active").lower() != "false",
        picklists=picklists,
        defaults=defaults,
    )


def object_from_metadata(
    name: str,
    *,
    object_meta: Mapping[str, Any] | None = None,
    fields: Mapping[str, Mapping[str, Any]] | None = None,
    record_types: Mapping[str, Mapping[str, Any]] | None = None,
    global_value_sets: Mapping[str, Mapping[str, Any]] | None = None,
    partial: bool = False,
) -> SfObject:
    """Un objet d'un dépôt SFDX, normalisé. `fields` et `record_types` : nom
    (celui du fichier) → contenu du fichier ; `object_meta` : contenu de
    `<Objet>.object-meta.xml` s'il existe. Lève MetadataError."""
    object_meta = object_meta or {}
    declared = fields or {}
    kinds = {
        (_text(meta, "fullName") or key): metadata_type(meta)[0] for key, meta in declared.items()
    }
    items: list[SfField] = []
    named = _name_field(object_meta)
    if named is not None:
        items.append(named)
    for key in sorted(declared):
        meta = declared[key]
        value_set = meta.get("valueSet")
        controller = _text(value_set, "controllingField") if isinstance(value_set, Mapping) else ""
        item = field_from_metadata(
            meta,
            object_name=name,
            name=key,
            global_value_sets=global_value_sets,
            controller_type=kinds.get(controller, ""),
        )
        if item is not None:
            items.append(item)
    return SfObject(
        name=name,
        label=_text(object_meta, "label"),
        description=_text(object_meta, "description"),
        partial=partial,
        fields=items,
        record_types=[
            record_type_from_metadata(meta, name=key)
            for key, meta in sorted((record_types or {}).items())
        ],
    )
