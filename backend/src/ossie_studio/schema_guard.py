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

- **à l'enregistrement**, chaque schéma n'admet que les mots-clés de sa liste blanche
  (`PROPERTY_KEYWORDS`, selon son type) : ceux qu'écrivent l'éditeur visuel et
  l'Inspecteur, et les extensions `x-…` du produit, que jsonschema ignore. Un `$ref` est
  refusé (ni l'écran ni le serveur ne gèrent les références), et un `pattern` doit se
  compiler avec RE2 (`compiled_pattern`) ;
- **à la validation**, le schéma appliqué est une copie réduite à cette liste blanche
  (`validation_schema`) : un modèle enregistré avant ces règles, ou poussé dans Git, se lit
  et se valide sans planter, et le mot-clé refusé y est sans effet ; le refus vient à la
  prochaine écriture du modèle ;
- **le validateur** (`guarded_validator`) a un registre vide, qui ne va jamais chercher un
  schéma ailleurs (`referencing.Registry()` sans fonction de récupération : une référence
  inconnue reste non résolue), et évalue `pattern` avec RE2, en temps linéaire. C'est le
  moteur déjà retenu pour les motifs saisis dans les règles (`governance/tag_rules.py`).

Les validateurs des schémas écrits dans le code (formats des fichiers, contrats du
composant de cartographie) n'en dépendent pas : leurs `$ref` sont locaux et connus.
"""

from __future__ import annotations

import functools
from collections.abc import Iterator, Mapping
from typing import Any

import re2  # type: ignore[import-untyped]
from jsonschema import Draft202012Validator, FormatChecker, validators
from jsonschema.exceptions import ValidationError
from referencing import Registry
from referencing.jsonschema import SchemaRegistry

# Une extension du produit (`x-key`, `x-multiline`, `x-referentiel`…) : admise partout,
# jsonschema ignore un mot-clé qu'il ne connaît pas.
EXTENSION_PREFIX = "x-"
# Annotations admises sur tout schéma : elles n'ont aucun effet sur la validation.
_ANNOTATIONS = frozenset({"type", "title", "description", "default"})
_BOUNDS = frozenset({"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"})
# La liste blanche, par type : les mots-clés de l'Inspecteur (`MANAGED` dans
# `frontend/src/cartographie/propertySettings.ts`) et de l'éditeur visuel pour ce type.
# `additionalProperties` n'est admis qu'en booléen (case « propriétés libres » de
# l'éditeur visuel) : un schéma à cet endroit échapperait à la liste.
PROPERTY_KEYWORDS: dict[str, frozenset[str]] = {
    "string": _ANNOTATIONS | {"enum", "format", "minLength", "maxLength", "pattern"},
    "integer": _ANNOTATIONS | {"enum"} | _BOUNDS,
    "number": _ANNOTATIONS | {"enum"} | _BOUNDS,
    "boolean": _ANNOTATIONS | {"enum"},
    "array": _ANNOTATIONS | {"items", "minItems", "maxItems", "uniqueItems"},
    "object": _ANNOTATIONS | {"properties", "required", "additionalProperties"},
}
# La racine d'un modèle de référentiel : un objet, qui peut déclarer son dialecte.
MODEL_KEYWORDS = PROPERTY_KEYWORDS["object"] | {"$schema"}


def keywords_of(schema: Mapping[str, Any]) -> frozenset[str]:
    """La liste blanche d'un schéma selon son `type` ; les seules annotations pour un type
    absent ou non pris en charge (refusé par ailleurs)."""
    kind = schema.get("type")
    return PROPERTY_KEYWORDS.get(kind, _ANNOTATIONS) if isinstance(kind, str) else _ANNOTATIONS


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


def validation_schema(schema: Any) -> Any:
    """Copie de `schema` réduite, à toute profondeur, aux mots-clés de sa liste blanche :
    ce qui est refusé à l'enregistrement est sans effet à la validation. Les extensions
    `x-…`, sans effet elles non plus, ne sont pas copiées."""
    if not isinstance(schema, Mapping):
        return schema
    allowed = keywords_of(schema)
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if str(key).startswith(EXTENSION_PREFIX) or not _admitted(key, value, allowed):
            continue
        if key == "properties":
            if not isinstance(value, Mapping):
                continue
            value = {name: validation_schema(sub) for name, sub in value.items()}
        elif key == "items":
            if not isinstance(value, Mapping | bool):
                continue
            value = validation_schema(value)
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


def guarded_validator(
    schema: Any, *, format_checker: FormatChecker | None = None
) -> Draft202012Validator:
    """Le validateur d'un schéma écrit par une personne : réduit à la liste blanche, sans
    récupération de référence, `pattern` par RE2."""
    return _GuardedValidator(
        validation_schema(schema), registry=_NO_RETRIEVAL, format_checker=format_checker
    )
