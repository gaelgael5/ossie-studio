"""Format raw commun des objets Salesforce (enabler f8d52291).

Un objet Salesforce s'écrit **de la même façon** dans `sources/<slug>/raw`, qu'il
vienne d'une org (API) ou d'un dépôt SFDX (XML). Les deux voies passent par la
même représentation intermédiaire (`SfObject`) et par le **même** assembleur
(`build_schema`) : il n'y a pas un format par voie. Chaque voie a son traducteur
de vocabulaire (`salesforce_describe` pour l'API, `salesforce_metadata` pour le
XML) qui rend cette représentation.

Ce module porte :

- la représentation intermédiaire (objet, champ, valeur de picklist, record type) ;
- le vocabulaire normalisé des types (`x-sf-type`) et leur fragment JSON Schema ;
- la règle des familles (`x-sf-family`) ;
- l'assembleur du schéma et sa sérialisation d'origine (`object_to_source`) ;
- le validateur de l'extension (appelé par `conventions.validate_schema`) ;
- la **partie commune** (`common_part`) : ce que les deux voies savent écrire à
  l'identique, base des tests croisés et de la comparaison org ↔ dépôt.

Description écrite : Conventions des schémas Salesforce (docflow ossie-studio, Documentation).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import unquote

from ossie_studio.parsers.conventions import ConventionError, schema_file

# Version du format : entre dans la version de l'extracteur d'org et du parseur
# SFDX, pour qu'un changement de format force la retransformation des deux.
FORMAT_VERSION = "1"

ENGINE = "salesforce"
KIND = "sobject"

FAMILY_CUSTOM = "custom"
FAMILY_STANDARD = "standard"
FAMILY_TECHNICAL = "technical"
FAMILIES: tuple[str, ...] = (FAMILY_CUSTOM, FAMILY_STANDARD, FAMILY_TECHNICAL)

K_FAMILY = "x-sf-family"
K_LABEL = "x-sf-label"
K_PARTIAL = "x-sf-partial"
K_RECORD_TYPES = "x-sf-record-types"
K_TYPE = "x-sf-type"
K_RAW_TYPE = "x-sf-raw-type"
K_HELP = "x-sf-help-text"
K_PRECISION = "x-sf-precision"
K_SCALE = "x-sf-scale"
K_EXTERNAL_ID = "x-sf-external-id"
K_FORMULA = "x-sf-formula"
K_RELATIONSHIP = "x-sf-relationship-name"
K_ON_DELETE = "x-sf-on-delete"
K_VALUES = "x-sf-values"
K_RESTRICTED = "x-sf-restricted"
K_CONTROLLING = "x-sf-controlling-field"
K_NAME_FIELD = "x-sf-name-field"
K_COMPOUND = "x-sf-compound-field"

ON_DELETE_CASCADE = "cascade"
ON_DELETE_RESTRICT = "restrict"
ON_DELETE_SET_NULL = "set-null"
ON_DELETES: tuple[str, ...] = (ON_DELETE_CASCADE, ON_DELETE_RESTRICT, ON_DELETE_SET_NULL)

# Type normalisé → fragment JSON Schema. Un type calculé par l'org sans type
# connu des deux voies (récapitulatif de cumul, anyType…) n'a pas de `type`.
SF_TYPES: dict[str, dict[str, Any]] = {
    "id": {"type": "string"},
    "text": {"type": "string"},
    "textarea": {"type": "string"},
    "long-textarea": {"type": "string"},
    "rich-textarea": {"type": "string", "contentMediaType": "text/html"},
    "encrypted-text": {"type": "string"},
    "email": {"type": "string", "format": "email"},
    "phone": {"type": "string"},
    "url": {"type": "string", "format": "uri"},
    "autonumber": {"type": "string"},
    "picklist": {"type": "string"},
    "multipicklist": {"type": "string"},
    "combobox": {"type": "string"},
    "checkbox": {"type": "boolean"},
    "number": {"type": "number"},
    "integer": {"type": "integer"},
    "long": {"type": "integer"},
    "currency": {"type": "number"},
    "percent": {"type": "number"},
    "date": {"type": "string", "format": "date"},
    "datetime": {"type": "string", "format": "date-time"},
    "time": {"type": "string", "format": "time"},
    "lookup": {"type": "string"},
    "master-detail": {"type": "string"},
    "external-lookup": {"type": "string"},
    "indirect-lookup": {"type": "string"},
    "metadata-relationship": {"type": "string"},
    "geolocation": {"type": "object"},
    "address": {"type": "object"},
    "summary": {},
    "base64": {"type": "string", "contentEncoding": "base64"},
    "anytype": {},
    "complex": {},
    "other": {},
}

RELATION_TYPES: frozenset[str] = frozenset(
    {"lookup", "master-detail", "external-lookup", "indirect-lookup", "metadata-relationship"}
)
PICKLIST_TYPES: frozenset[str] = frozenset({"picklist", "multipicklist", "combobox"})
# Types dont la longueur est une donnée de structure, écrite par les deux voies.
LENGTH_TYPES: frozenset[str] = frozenset(
    {"text", "textarea", "long-textarea", "rich-textarea", "encrypted-text"}
)
DECIMAL_TYPES: frozenset[str] = frozenset({"number", "currency", "percent"})
# Champs que l'org calcule elle-même : jamais écrits par un utilisateur.
_COMPUTED_TYPES: frozenset[str] = frozenset({"autonumber", "summary"})

TEXTAREA_LENGTH = 255
NAME_FIELD_LENGTH = 80


@dataclass
class SfValue:
    """Une valeur de picklist. `controlling` : valeurs du champ de contrôle pour
    lesquelles elle est proposée (None si la picklist n'est pas dépendante)."""

    value: str
    label: str = ""
    active: bool = True
    default: bool = False
    controlling: list[str] | None = None


@dataclass
class SfField:
    """Un champ, dans le vocabulaire normalisé (ni celui de l'API, ni celui du XML)."""

    name: str
    type: str
    label: str = ""
    description: str = ""
    help_text: str = ""
    length: int | None = None
    precision: int | None = None
    scale: int | None = None
    required: bool = False
    unique: bool = False
    external_id: bool = False
    formula: str | None = None
    default: str | None = None
    targets: list[str] = field(default_factory=list)
    relationship_name: str = ""
    on_delete: str = ""
    values: list[SfValue] | None = None
    restricted: bool = False
    controlling_field: str = ""
    name_field: bool = False
    compound_field: str = ""
    raw_type: str = ""


@dataclass
class SfRecordType:
    """Un record type. `picklists` : par champ picklist, les valeurs autorisées ;
    `defaults` : par champ, la valeur proposée par défaut."""

    name: str
    label: str = ""
    active: bool = True
    picklists: dict[str, list[str]] = field(default_factory=dict)
    defaults: dict[str, str] = field(default_factory=dict)


@dataclass
class SfObject:
    """Un objet Salesforce normalisé. `partial` : le dépôt n'en porte qu'une partie
    (objet standard étendu, objet défini ailleurs)."""

    name: str
    label: str = ""
    description: str = ""
    partial: bool = False
    fields: list[SfField] = field(default_factory=list)
    record_types: list[SfRecordType] = field(default_factory=list)


def clean_text(value: Any) -> str:
    """Texte libre tel qu'écrit, aux fins de ligne près (`\\r\\n` → `\\n`) et sans
    blancs de bord : l'API et le XML ne rendent pas les mêmes fins de ligne."""
    if value is None:
        return ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n").strip()


def record_type_picklists(
    metadata: Mapping[str, Any],
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """(valeurs autorisées, valeur par défaut) par champ picklist, lues dans la
    métadonnée d'un record type. Même forme pour l'API (Tooling, `valueName`) et
    pour le XML d'un dépôt (`fullName`) ; les valeurs y sont encodées façon URL."""
    picklists: dict[str, list[str]] = {}
    defaults: dict[str, str] = {}
    entries = metadata.get("picklistValues") or []
    for entry in entries if isinstance(entries, list) else [entries]:
        if not isinstance(entry, Mapping) or not entry.get("picklist"):
            continue
        name = str(entry["picklist"])
        values = entry.get("values") or []
        allowed: list[str] = []
        for value in values if isinstance(values, list) else [values]:
            if not isinstance(value, Mapping):
                continue
            raw = value.get("valueName", value.get("fullName"))
            if raw is None:
                continue
            decoded = unquote(str(raw))
            allowed.append(decoded)
            if str(value.get("default")).lower() == "true":
                defaults[name] = decoded
        picklists[name] = allowed
    return picklists, defaults


# ── Familles ───────────────────────────────────────────────────────────────────

_TECHNICAL_SUFFIXES = ("History", "Share", "Feed", "ChangeEvent")
_CUSTOM_SUFFIX = re.compile(r"__[a-z]+$")


def classify_family(name: str) -> str:
    """Famille d'un objet, d'après son **nom d'API seul** (les deux voies n'ont que
    lui en commun) :

    - `technical` : objet satellite que la plateforme génère pour un autre objet,
      reconnu à son suffixe — `History`, `Share`, `Feed`, `ChangeEvent`
      (`AccountHistory`, `Facture__Share`, `CaseFeed`, `Facture__ChangeEvent`) ;
    - `custom` : objet créé dans l'org, reconnu au suffixe `__` suivi de minuscules
      (`__c`, `__mdt`, `__e`, `__b`, `__x`, `__kav`…) ;
    - `standard` : tout le reste.

    Le suffixe technique passe en premier ; il ne s'applique pas à un nom qui se
    réduit au suffixe (`Share` seul)."""
    for suffix in _TECHNICAL_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return FAMILY_TECHNICAL
    if _CUSTOM_SUFFIX.search(name):
        return FAMILY_CUSTOM
    return FAMILY_STANDARD


def is_custom_name(name: str) -> bool:
    """Un nom d'API de champ ou d'objet créé dans l'org (`Montant__c`)."""
    return name.endswith("__c")


# ── Assemblage du schéma ───────────────────────────────────────────────────────


def _value_entry(value: SfValue) -> dict[str, Any]:
    entry: dict[str, Any] = {"value": value.value}
    if value.label:
        entry["label"] = value.label
    if not value.active:
        entry["active"] = False
    if value.default:
        entry["default"] = True
    if value.controlling is not None:
        entry["controllingValues"] = sorted(set(value.controlling))
    return entry


def _field_fragment(item: SfField) -> dict[str, Any]:
    kind = item.type if item.type in SF_TYPES else "other"
    fragment: dict[str, Any] = dict(SF_TYPES[kind])
    fragment[K_TYPE] = kind
    if kind == "other" and item.raw_type:
        fragment[K_RAW_TYPE] = item.raw_type
    if item.label:
        fragment[K_LABEL] = item.label
    if item.description:
        fragment["description"] = item.description
    if item.help_text:
        fragment[K_HELP] = item.help_text
    computed = item.formula is not None or kind in _COMPUTED_TYPES
    if kind in LENGTH_TYPES and item.length and item.formula is None:
        fragment["maxLength"] = item.length
    if kind in DECIMAL_TYPES and item.precision is not None:
        fragment[K_PRECISION] = item.precision
        fragment[K_SCALE] = item.scale or 0
    if item.formula is not None:
        fragment[K_FORMULA] = item.formula
    if computed:
        fragment["readOnly"] = True
    elif item.default is not None and kind not in PICKLIST_TYPES:
        fragment["x-default"] = item.default
    if item.external_id:
        fragment[K_EXTERNAL_ID] = True
    if item.targets:
        refs = [{"table": target, "column": "Id"} for target in sorted(set(item.targets))]
        fragment["x-references"] = refs[0] if len(refs) == 1 else refs
        if item.relationship_name:
            fragment[K_RELATIONSHIP] = item.relationship_name
        if item.on_delete:
            fragment[K_ON_DELETE] = item.on_delete
    if item.values is not None:
        fragment[K_VALUES] = [_value_entry(value) for value in item.values]
        if kind == "picklist":
            fragment["enum"] = [value.value for value in item.values if value.active]
        if item.restricted:
            fragment[K_RESTRICTED] = True
        if item.controlling_field:
            fragment[K_CONTROLLING] = item.controlling_field
    if item.name_field:
        fragment[K_NAME_FIELD] = True
    if item.compound_field:
        fragment[K_COMPOUND] = item.compound_field
    return fragment


def _record_type_entry(record_type: SfRecordType) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": record_type.name, "active": record_type.active}
    if record_type.label:
        entry["label"] = record_type.label
    picklists: dict[str, Any] = {}
    for name in sorted(record_type.picklists):
        picked: dict[str, Any] = {"values": sorted(set(record_type.picklists[name]))}
        if record_type.defaults.get(name):
            picked["default"] = record_type.defaults[name]
        picklists[name] = picked
    if picklists:
        entry["picklists"] = picklists
    return entry


def build_schema(obj: SfObject) -> dict[str, Any]:
    """Le schéma d'un objet Salesforce. **Seul** assembleur : les deux voies y
    passent, ce qui garantit un format unique."""
    schema: dict[str, Any] = {
        "$id": schema_file(obj.name),
        "title": obj.name,
        "type": "object",
        "x-engine": ENGINE,
        "x-kind": KIND,
        K_FAMILY: classify_family(obj.name),
    }
    if obj.label:
        schema[K_LABEL] = obj.label
    if obj.description:
        schema["description"] = obj.description
    if obj.partial:
        schema[K_PARTIAL] = True
    properties: dict[str, Any] = {}
    required: list[str] = []
    unique: list[list[str]] = []
    for item in sorted(obj.fields, key=lambda f: f.name):
        properties[item.name] = _field_fragment(item)
        if item.required:
            required.append(item.name)
        if item.unique:
            unique.append([item.name])
        if item.name == "Id" and item.type == "id":
            schema["x-primary-key"] = ["Id"]
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = required
    if unique:
        schema["x-unique-keys"] = unique
    if obj.record_types:
        schema[K_RECORD_TYPES] = [
            _record_type_entry(rt) for rt in sorted(obj.record_types, key=lambda r: r.name)
        ]
    return schema


# ── Original normalisé (checksum de la voie org) ───────────────────────────────


def object_to_source(obj: SfObject) -> bytes:
    """L'objet normalisé en JSON **déterministe** : l'« original » de la voie org,
    sur lequel la collecte calcule le checksum. Il ne porte que la structure
    (ni horodatage, ni URL, ni identifiant d'enregistrement)."""
    data = asdict(obj)
    data["fields"] = sorted(data["fields"], key=lambda f: f["name"])
    data["record_types"] = sorted(data["record_types"], key=lambda r: r["name"])
    return (json.dumps(data, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def object_from_source(raw: bytes | str) -> SfObject:
    """Relit un original normalisé. Lève ValueError s'il est illisible."""
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise ValueError("not a normalized Salesforce object")
    fields: list[SfField] = []
    for entry in data.get("fields") or []:
        values = entry.get("values")
        fields.append(
            SfField(
                **{
                    **entry,
                    "values": None if values is None else [SfValue(**v) for v in values],
                }
            )
        )
    record_types = [SfRecordType(**entry) for entry in data.get("record_types") or []]
    return SfObject(
        name=data["name"],
        label=str(data.get("label") or ""),
        description=str(data.get("description") or ""),
        partial=bool(data.get("partial")),
        fields=fields,
        record_types=record_types,
    )


# ── Validateur ─────────────────────────────────────────────────────────────────


def is_salesforce_object(schema: dict[str, Any]) -> bool:
    """Un schéma d'objet Salesforce : c'est `x-engine: salesforce` qui le dit."""
    return schema.get("x-engine") == ENGINE


def _record_type_error(detail: str) -> ConventionError:
    return ConventionError("sf_record_type_invalid", detail)


def _known_values(prop: Any) -> set[str] | None:
    """Les valeurs déclarées d'un champ picklist du schéma, None s'il n'en déclare pas."""
    if not isinstance(prop, dict):
        return None
    values = prop.get(K_VALUES)
    if not isinstance(values, list):
        return None
    return {str(v.get("value")) for v in values if isinstance(v, dict)}


def _validate_values(name: str, prop: dict[str, Any]) -> None:
    values = prop.get(K_VALUES)
    if values is None:
        return
    if not isinstance(values, list):
        raise ConventionError("sf_values_invalid", name)
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, dict) or not isinstance(value.get("value"), str):
            raise ConventionError("sf_values_invalid", name)
        if value["value"] in seen:
            raise ConventionError("sf_values_invalid", f"{name}: {value['value']}")
        seen.add(value["value"])


def _validate_record_types(schema: dict[str, Any], properties: dict[str, Any]) -> None:
    record_types = schema.get(K_RECORD_TYPES)
    if record_types is None:
        return
    if not isinstance(record_types, list):
        raise _record_type_error("")
    names: set[str] = set()
    for record_type in record_types:
        if not isinstance(record_type, dict):
            raise _record_type_error("")
        name = record_type.get("name")
        if not isinstance(name, str) or not name or name in names:
            raise _record_type_error(str(name or ""))
        names.add(name)
        picklists = record_type.get("picklists")
        if picklists is None:
            continue
        if not isinstance(picklists, dict):
            raise _record_type_error(name)
        for field_name, picked in picklists.items():
            values = picked.get("values") if isinstance(picked, dict) else None
            if not isinstance(values, list):
                raise _record_type_error(f"{name}.{field_name}")
            default = picked.get("default")
            # Un objet partiel ne porte pas ses picklists standard : la valeur
            # d'un champ que le schéma ne déclare pas ne se vérifie pas.
            known = _known_values(properties.get(field_name))
            if known is None:
                if field_name in properties:
                    raise _record_type_error(f"{name}.{field_name}")
                continue
            for value in [*values, *([default] if default is not None else [])]:
                if str(value) not in known:
                    raise ConventionError(
                        "sf_record_type_unknown_value", f"{name}.{field_name}: {value}"
                    )


def validate_salesforce_schema(schema: dict[str, Any]) -> None:
    """Règles propres à un objet Salesforce. Lève ConventionError (règle stable) :

    - `sf_identity` : `title` absent, ou `$id` qui n'est pas `<title>.schema.yaml` ;
    - `sf_family_missing` / `sf_family_invalid` : `x-sf-family` absent ou hors liste ;
    - `sf_type_missing` / `sf_type_invalid` : champ sans `x-sf-type`, ou type hors
      du vocabulaire normalisé ;
    - `sf_values_invalid` : `x-sf-values` mal formé ou valeur en double ;
    - `sf_record_type_invalid` : `x-sf-record-types` mal formé ;
    - `sf_record_type_unknown_value` : un record type cite une valeur que la
      picklist du schéma ne déclare pas.
    """
    title = schema.get("title")
    if not isinstance(title, str) or not title or schema.get("$id") != schema_file(title):
        raise ConventionError("sf_identity", str(title or ""))
    family = schema.get(K_FAMILY)
    if family is None:
        raise ConventionError("sf_family_missing", title)
    if family not in FAMILIES:
        raise ConventionError("sf_family_invalid", str(family))
    properties = schema.get("properties") or {}
    if not isinstance(properties, dict):
        raise ConventionError("not_object", "properties")
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            raise ConventionError("sf_type_missing", str(name))
        kind = prop.get(K_TYPE)
        if kind is None:
            raise ConventionError("sf_type_missing", str(name))
        if kind not in SF_TYPES:
            raise ConventionError("sf_type_invalid", f"{name}: {kind}")
        _validate_values(str(name), prop)
    _validate_record_types(schema, properties)


# ── Partie commune aux deux voies ──────────────────────────────────────────────

# Clefs de racine que seule une voie sait écrire.
_ROUTE_ROOT_KEYS = (K_PARTIAL, "x-primary-key", "x-source")


def _common_field(prop: dict[str, Any]) -> dict[str, Any]:
    out = dict(prop)
    values = prop.get(K_VALUES)
    if isinstance(values, list):
        # Valeurs inactives : l'org peut ne pas les rendre toutes.
        out[K_VALUES] = [v for v in values if isinstance(v, dict) and v.get("active", True)]
    return out


def common_part(schema: dict[str, Any]) -> dict[str, Any]:
    """Ce que les deux voies écrivent **à l'identique** pour un même objet : ses
    champs personnalisés (`*__c`), le champ nom d'un objet personnalisé, ses
    record types ; le libellé et la description d'un objet personnalisé.

    Hors partie commune : les champs standard et système (l'org seule les
    connaît), les composants d'un champ composé, les valeurs inactives d'une
    picklist, `x-sf-partial`, `x-primary-key`, et le libellé d'un objet standard
    (le dépôt ne le porte pas)."""
    out = {key: value for key, value in schema.items() if key not in _ROUTE_ROOT_KEYS}
    custom_object = is_custom_name(str(schema.get("title") or ""))
    if not custom_object:
        out.pop(K_LABEL, None)
        out.pop("description", None)
    properties = schema.get("properties") or {}
    kept: dict[str, Any] = {}
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            continue
        if is_custom_name(name) or (custom_object and prop.get(K_NAME_FIELD)):
            kept[name] = _common_field(prop)
    out.pop("properties", None)
    if kept:
        out["properties"] = kept
    for key in ("required",):
        names = [name for name in schema.get(key) or [] if name in kept]
        out.pop(key, None)
        if names:
            out[key] = names
    unique = [
        list(names)
        for names in schema.get("x-unique-keys") or []
        if all(name in kept for name in names)
    ]
    out.pop("x-unique-keys", None)
    if unique:
        out["x-unique-keys"] = unique
    return out
