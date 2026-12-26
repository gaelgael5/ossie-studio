"""La garde des JSON Schema écrits par les personnes : le modèle d'un référentiel, les
propriétés ajoutées d'un type de la cartographie, le modèle des définitions (faille H5).

Ces schémas viennent de l'écran, d'un agent ou d'un fichier poussé dans Git, et jsonschema
les appliquait tels quels :

- un `$ref` inconnu était cherché sur le réseau ou le disque (`http://…`, `file:///…`),
  depuis le serveur, sans garde ni délai : requête vers une adresse interne, lecture d'un
  fichier JSON du serveur (son contenu se devinait par une valeur refusée ou acceptée),
  attente sans fin sur une adresse qui ne répond pas ;
- `pattern` était évalué par `re`, à retour arrière : un motif comme `^(a+)+$` prend un
  temps exponentiel à refuser une chaîne de quelques dizaines de caractères ;
- tout autre mot-clé passait sans contrôle (`patternProperties`, lui aussi évalué par `re`,
  `not`, `if`…) : du comportement que personne n'avait voulu.

D'où trois règles, les mêmes pour les trois familles de modèles :

- **à l'enregistrement du modèle**, chaque schéma n'admet que les mots-clés de sa liste
  blanche (`PROPERTY_KEYWORDS`, selon son type) : ceux qu'écrivent l'éditeur visuel et
  l'Inspecteur, des annotations sans danger qu'un modèle écrit à la main porte souvent, et
  les extensions `x-…` du produit, que jsonschema ignore. Un `$ref` est refusé (ni l'écran
  ni le serveur ne gèrent les références), un `pattern` doit se compiler avec RE2
  (`compiled_pattern`), et la valeur de chaque mot-clé gardé doit suivre le méta-schéma
  2020-12 (`invalid_keywords`) : `minimum: "5"` ou `multipleOf: 0` faisaient planter la
  validation des valeurs ;
- **à la validation**, le schéma appliqué est une copie réduite à cette liste blanche, sans
  les mots-clés dont la valeur ne suit pas le méta-schéma (`validation_schema`) : un modèle
  enregistré avant ces règles, ou poussé dans Git, se lit et se valide sans planter, et le
  mot-clé refusé y est sans effet. Ces refus ne bloquent donc que la prochaine écriture du
  modèle lui-même, jamais celle de ses valeurs ni la publication, qui les signale ;
- **le validateur** (`guarded_validator`) a un registre vide, qui ne va jamais chercher un
  schéma ailleurs (`referencing.Registry()` sans fonction de récupération : une référence
  inconnue reste non résolue), et évalue `pattern` avec RE2, en temps linéaire. C'est le
  moteur déjà retenu pour les motifs saisis dans les règles (`governance/tag_rules.py`).

**La profondeur** (défaut D15 de la campagne du 24/12/2026) : un schéma imbriqué sur une
centaine de niveaux (`items` dans `items`, `properties` dans `properties`) épuisait la pile
de Python (`RecursionError`) dans le contrôle du méta-schéma : erreur 500, validation de
l'espace en échec. Au-delà de `MAX_SCHEMA_DEPTH` niveaux de sous-schémas, le schéma est
refusé à l'enregistrement (`SCHEMA_TOO_DEEP`, `schema_too_deep`) et, à la validation, les
niveaux en trop sont sans effet (la copie réduite s'arrête à la borne). La profondeur se
mesure sans récursion (`schema_too_deep`). La limite de récursion de Python n'est pas
relevée : le défaut reviendrait plus loin, et une pile trop profonde fait tomber le
processus.

Les validateurs des schémas écrits dans le code (formats des fichiers, contrats du
composant de cartographie) n'en dépendent pas : leurs `$ref` sont locaux et connus.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import re2  # type: ignore[import-untyped]
from jsonschema import Draft202012Validator, FormatChecker, validators
from jsonschema.exceptions import ValidationError
from referencing import Registry
from referencing.jsonschema import SchemaRegistry

# Une extension du produit (`x-key`, `x-multiline`, `x-referentiel`…) : admise partout,
# jsonschema ignore un mot-clé qu'il ne connaît pas.
EXTENSION_PREFIX = "x-"
# Admis sur tout schéma : des annotations, sans effet sur la validation, et `const`, une
# valeur à égaler. Aucun ne porte de sous-schéma ni de motif ; un modèle écrit à la main
# porte souvent `examples`, `$comment` ou `deprecated`.
_COMMON = frozenset(
    {
        "type",
        "title",
        "description",
        "default",
        "examples",
        "$comment",
        "deprecated",
        "readOnly",
        "writeOnly",
        "const",
    }
)
_BOUNDS = frozenset({"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"})
# La liste blanche, par type : les mots-clés de l'Inspecteur (`MANAGED` dans
# `frontend/src/cartographie/propertySettings.ts`) et de l'éditeur visuel pour ce type.
# `additionalProperties` n'est admis qu'en booléen (case « propriétés libres » de
# l'éditeur visuel) : un schéma à cet endroit échapperait à la liste.
PROPERTY_KEYWORDS: dict[str, frozenset[str]] = {
    "string": _COMMON | {"enum", "format", "minLength", "maxLength", "pattern"},
    "integer": _COMMON | {"enum"} | _BOUNDS,
    "number": _COMMON | {"enum"} | _BOUNDS,
    "boolean": _COMMON | {"enum"},
    "array": _COMMON | {"items", "minItems", "maxItems", "uniqueItems"},
    "object": _COMMON | {"properties", "required", "additionalProperties"},
}
# Profondeur de sous-schémas admise (`properties`, `items`). L'éditeur visuel n'en écrit
# que quelques-uns ; le contrôle du méta-schéma épuisait la pile vers 100 niveaux, la borne
# garde une large marge, même appelée d'une pile déjà chargée.
MAX_SCHEMA_DEPTH = 32
# Le code du refus d'un schéma plus profond.
SCHEMA_TOO_DEEP = "schema_too_deep"
# La racine d'un modèle de référentiel : un objet, qui peut déclarer son dialecte.
MODEL_KEYWORDS = PROPERTY_KEYWORDS["object"] | {"$schema"}


def keywords_of(schema: Mapping[str, Any]) -> frozenset[str]:
    """La liste blanche d'un schéma selon son `type` ; les seuls mots-clés communs pour un
    type absent ou non pris en charge (refusé par ailleurs)."""
    kind = schema.get("type")
    return PROPERTY_KEYWORDS.get(kind, _COMMON) if isinstance(kind, str) else _COMMON


def _admitted(key: object, value: object, allowed: frozenset[str]) -> bool:
    if str(key).startswith(EXTENSION_PREFIX):
        return True
    if key == "additionalProperties":
        return key in allowed and isinstance(value, bool)
    return key in allowed


def unsupported_keywords(schema: Mapping[str, Any], allowed: frozenset[str]) -> list[str]:
    """Les mots-clés de `schema` hors de `allowed`, dans l'ordre du fichier."""
    return [str(key) for key, value in schema.items() if not _admitted(key, value, allowed)]


def is_local_ref(ref: object) -> bool:
    """Une référence à l'intérieur du même schéma (`#/$defs/…`), et non vers une adresse
    ou un fichier."""
    return isinstance(ref, str) and ref.startswith("#")


@functools.lru_cache(maxsize=1024)
def _compiled(pattern: str) -> Any | None:
    options = re2.Options()
    # Un motif refusé est un refus nommé, pas une ligne sur la sortie d'erreur du serveur.
    options.log_errors = False
    try:
        return re2.compile(pattern, options)
    except (re2.error, UnicodeError):
        return None


def compiled_pattern(pattern: object) -> Any | None:
    """Le motif compilé par RE2 ; None si ce n'est pas un texte, ou si RE2 ne sait pas
    l'évaluer en temps linéaire (référence arrière, lookahead…) ou ne le lit pas."""
    return _compiled(pattern) if isinstance(pattern, str) else None


def _subschemas(schema: Mapping[str, Any]) -> Iterator[Any]:
    """Les sous-schémas que suit la copie réduite : propriétés et éléments d'un tableau."""
    properties = schema.get("properties")
    if isinstance(properties, Mapping):
        yield from properties.values()
    items = schema.get("items")
    if isinstance(items, Mapping):
        yield items


def schema_too_deep(schema: Any) -> bool:
    """Vrai si `schema` imbrique plus de `MAX_SCHEMA_DEPTH` niveaux de sous-schémas.
    Parcours sans récursion, arrêté dès la borne passée : un schéma de 3 000 niveaux se
    mesure aussi vite qu'un autre."""
    pending: list[tuple[Any, int]] = [(schema, 0)]
    while pending:
        node, depth = pending.pop()
        if not isinstance(node, Mapping):
            continue
        if depth > MAX_SCHEMA_DEPTH:
            return True
        pending.extend((sub, depth + 1) for sub in _subschemas(node))
    return False


def _reduced(schema: Any, depth: int = 0) -> Any:
    """Copie de `schema` réduite, à toute profondeur, aux mots-clés de sa liste blanche.
    Les extensions `x-…`, sans effet, ne sont pas copiées ; un sous-schéma qui n'en est pas
    un (une propriété décrite par un nombre), ni un motif que RE2 ne compile pas, non plus :
    tous deux sont refusés à l'enregistrement. Au-delà de `MAX_SCHEMA_DEPTH`, un
    sous-schéma devient le schéma vide, qui accepte tout (refusé à l'enregistrement)."""
    if not isinstance(schema, Mapping):
        return schema
    if depth > MAX_SCHEMA_DEPTH:
        return {}
    allowed = keywords_of(schema)
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if str(key).startswith(EXTENSION_PREFIX) or not _admitted(key, value, allowed):
            continue
        if key == "properties":
            if not isinstance(value, Mapping):
                continue
            value = {
                name: _reduced(sub, depth + 1)
                for name, sub in value.items()
                if isinstance(sub, Mapping | bool)
            }
        elif key == "items":
            if not isinstance(value, Mapping | bool):
                continue
            value = _reduced(value, depth + 1)
        elif key == "pattern" and compiled_pattern(value) is None:
            continue
        out[key] = value
    return out


def _pattern(
    validator: Draft202012Validator, pattern: object, instance: Any, schema: object
) -> Iterator[ValidationError]:
    """`pattern` évalué par RE2, en temps linéaire. Comme le veut JSON Schema, le motif
    cherche dans le texte (`^`…`$` pour le texte entier). Un motif que RE2 ne compile pas,
    dans un modèle écrit avant cette règle ou poussé dans Git, est sans effet : son refus
    vient à la prochaine écriture du modèle."""
    if not validator.is_type(instance, "string"):
        return
    compiled = compiled_pattern(pattern)
    if compiled is None:
        return
    try:
        found = compiled.search(instance)
    except UnicodeError:
        # RE2 lit de l'UTF-8 : un texte qui ne s'y écrit pas (demi-paire de substitution
        # venue d'un `\ud800` JSON) ne peut pas suivre le motif ; refusé, sans erreur 500.
        found = None
    if found is None:
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


# Une copie de Draft202012Validator (même méta-schéma, mêmes mots-clés), `pattern` remplacé ;
# d'où son type. `extend` n'est pas annoté dans les types de jsonschema.
_GuardedValidator: type[Draft202012Validator] = validators.extend(  # type: ignore[no-untyped-call]
    Draft202012Validator, validators={"pattern": _pattern}
)
# Aucune fonction de récupération : une référence ni locale ni vers un méta-schéma connu
# (que jsonschema ajoute de lui-même) n'est jamais cherchée ailleurs. Immuable, partagé.
_NO_RETRIEVAL: SchemaRegistry = Registry()

# --- La valeur des mots-clés : le méta-schéma 2020-12 ---------------------------------------
# Un mot-clé admis peut porter une valeur que jsonschema ne sait pas appliquer : la
# validation d'une valeur plantait alors (`3 < "5"`, division par `multipleOf: 0`). Le
# méta-schéma du dialecte le dit avant : il est livré avec jsonschema (registre vide, rien
# n'est récupéré), et sans contrôle des formats (`format: regex` compilerait avec `re`).

# Segment d'un chemin de champ qui désigne les éléments d'un tableau (« champ[] »).
ITEMS = "[]"
_META = _GuardedValidator(Draft202012Validator.META_SCHEMA, registry=_NO_RETRIEVAL)


def _keyword_path(path: Sequence[object]) -> tuple[object, ...]:
    """Le chemin, dans le schéma, du mot-clé en cause dans une erreur du méta-schéma :
    `properties` (suivi du nom) et `items` mènent à un sous-schéma, tout autre segment est
    le mot-clé. Vide pour une erreur sur le schéma entier."""
    out: list[object] = []
    i = 0
    while i < len(path):
        key = path[i]
        if key == "properties" and i + 2 < len(path):
            out += [key, path[i + 1]]
            i += 2
        elif key == "items" and i + 1 < len(path):
            out.append(key)
            i += 1
        else:
            out.append(key)
            break
    return tuple(out)


def _scan(reduced: Any) -> tuple[tuple[object, ...], ...]:
    found: dict[tuple[object, ...], None] = {}
    for error in _META.iter_errors(reduced):
        where = _keyword_path(list(error.absolute_path))
        if where:
            found[where] = None
    return tuple(found)


@functools.lru_cache(maxsize=2048)
def _scan_text(text: str) -> tuple[tuple[object, ...], ...]:
    return _scan(json.loads(text))


def _misfits(reduced: Any) -> tuple[tuple[object, ...], ...]:
    """Les mots-clés de la copie réduite que le méta-schéma refuse, par leur chemin. Le
    contrôle coûte quelques millisecondes : il est gardé par texte du schéma, car le schéma
    d'un type se valide pour chacun de ses objets."""
    if not isinstance(reduced, Mapping):
        return ()
    try:
        text = json.dumps(reduced, default=repr)
    except (TypeError, ValueError):
        return _scan(reduced)
    return _scan_text(text)


def _child(node: Any, key: object) -> Any:
    """Le sous-schéma `key` de `node` ; le texte JSON du contrôle a pu changer une clé en
    texte (propriété au nom numérique), d'où la comparaison des textes."""
    if not isinstance(node, Mapping):
        return None
    if key in node:
        return node[key]
    return next((value for name, value in node.items() if str(name) == str(key)), None)


def invalid_keywords(schema: Any) -> list[tuple[tuple[str, ...], str]]:
    """Les mots-clés admis de `schema` dont la valeur ne suit pas le méta-schéma : (chemin
    du champ, mot-clé). Le chemin donne les noms des propriétés, `ITEMS` pour les éléments
    d'un tableau ; vide pour le schéma lui-même. Un schéma trop imbriqué donne en tête
    (chemin vide, `SCHEMA_TOO_DEEP`) ; ses niveaux en trop ne sont pas contrôlés."""
    out: list[tuple[tuple[str, ...], str]] = []
    if schema_too_deep(schema):
        out.append(((), SCHEMA_TOO_DEEP))
    for where in _misfits(_reduced(schema)):
        field: list[str] = []
        i = 0
        while i < len(where) - 1:
            if where[i] == "properties":
                field.append(str(where[i + 1]))
                i += 2
            else:
                field.append(ITEMS)
                i += 1
        out.append((tuple(field), str(where[-1])))
    return out


def validation_schema(schema: Any) -> Any:
    """Copie de `schema` réduite, à toute profondeur, aux mots-clés de sa liste blanche, sans
    ceux dont la valeur ne suit pas le méta-schéma : ce qui est refusé à l'enregistrement est
    sans effet à la validation, et rien ne la fait planter."""
    reduced = _reduced(schema)
    for where in _misfits(reduced):
        node = reduced
        for key in where[:-1]:
            node = _child(node, key)
        if isinstance(node, dict):
            node.pop(next((k for k in node if str(k) == str(where[-1])), where[-1]), None)
    return reduced


def guarded_validator(
    schema: Any, *, format_checker: FormatChecker | None = None
) -> Draft202012Validator:
    """Le validateur d'un schéma écrit par une personne : réduit à la liste blanche, sans
    récupération de référence, `pattern` par RE2."""
    return _GuardedValidator(
        validation_schema(schema), registry=_NO_RETRIEVAL, format_checker=format_checker
    )
