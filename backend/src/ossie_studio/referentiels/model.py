"""Le modèle d'un référentiel : un JSON Schema 2020-12 de type `object`, écrit
en YAML (`modele.schema.yaml`), avec sa clé sous `x-key`.

Types de propriété acceptés, à toute profondeur : chaîne (éventuellement
`format: date` ou `date-time`, ou `enum` de chaînes), entier, nombre, booléen,
**objet** et **tableau** (d'objets ou de valeurs simples). Gael : « comment ça
ferait si l'objet avait un tableau d'objets ? ».

**Mots-clés admis** (faille H5) : ceux de la liste blanche de chaque type
(`schema_guard.PROPERTY_KEYWORDS` : annotations, `const`, `enum`, `format`, longueurs,
`pattern` qu'évalue RE2, bornes, `items`, `properties`, `required`, `additionalProperties`
booléen) et les extensions `x-…`, chacun avec une valeur que suit le méta-schéma 2020-12 ;
le reste est refusé. Un `$ref` l'est toujours : ni l'écran ni le serveur ne gèrent les
références, et une référence vers une adresse ou un fichier ferait sortir le serveur.

Deux sortes de problèmes, donc : ceux de **forme** (`check_model`), sans lesquels le
modèle ne se lit pas (type, clé, label…), qui bloquent toute écriture du référentiel et sa
publication ; ceux des **mots-clés** (`model_keyword_problems`), sans effet à la validation
(`schema_guard` les écarte), qui ne bloquent que l'écriture du modèle lui-même
(`check_model_to_write`) : un modèle enregistré avant la règle laisse écrire ses valeurs,
et la publication les signale sans bloquer.

La clé (`x-key`) est une liste ordonnée d'une ou plusieurs propriétés de premier
niveau (clé composée possible), **simples** et **obligatoires**.

Le **label** (`x-label`, ticket 16802124) : le nom d'**une** propriété de premier
niveau, simple, qui donne le libellé d'une valeur. Gael : « à côté de l'information
qui identifie la clef dans le referentiel il en faut une autre pour identifier le
Label ». Facultatif ; il s'affiche à la place de la clé (cartographie), mais c'est
toujours la clé qui est enregistrée. Il peut être facultatif dans les valeurs : une
valeur sans label montre sa clé.

Les **tags** (`x-tags`, ticket 43478978) : des étiquettes libres qui classent le
référentiel (« entreprise », « contrainte »…). Gael : « on dit simplement que l'on
peut taguer les référentiels et que tout se résout comme pour les référentiels ».
Facultatifs ; chacun non vide, au plus 40 caractères, sans doublon (casse comprise).

La **contrainte** d'un champ (`x-referentiel`, ticket f3363062) : posée sur le
schéma d'un champ simple, à toute profondeur, elle nomme le référentiel (à clé simple)
dont les clés sont les seules valeurs admises. Gael : « je voudrais que coté referentiel
on puisse avoir une contrainte vers un autre referentiel. j'enlèverais l'enum ». Règles
liées au contenu de l'espace : `constraints.py`.

L'**usage interne** (`x-interne`, ticket 46a4c5cb) : un booléen ; vrai, le
référentiel sert l'application elle-même (les icônes de la cartographie…), et le
voir comme le modifier demandent des capacités en plus (`referentiels:internal_*`).

Sortie déterministe : les propriétés gardent leur ordre de déclaration ; même
modèle, mêmes octets.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import yaml

from ossie_studio.parsers.conventions import SchemaReadError, check_json_types, load_schema
from ossie_studio.referentiels.errors import Problem, ReferentielError
from ossie_studio.schema_guard import (
    ITEMS,
    MAX_SCHEMA_DEPTH,
    MODEL_KEYWORDS,
    PROPERTY_KEYWORDS,
    SCHEMA_TOO_DEEP,
    compiled_pattern,
    invalid_keywords,
    is_local_ref,
    keywords_of,
    schema_too_deep,
    unsupported_keywords,
)
from ossie_studio.slugs import is_valid_slug

KEY_KEYWORD = "x-key"
LABEL_KEYWORD = "x-label"
CONSTRAINT_KEYWORD = "x-referentiel"
# `ITEMS` (de `schema_guard`) : le segment du chemin d'un champ qui désigne les éléments
# d'un tableau (« Subscriptions[] »).
TAGS_KEYWORD = "x-tags"
INTERNAL_KEYWORD = "x-interne"
MAX_TAG_LENGTH = 40
SIMPLE_TYPES = frozenset({"string", "integer", "number", "boolean"})
# `svg-path` (ticket 95fec2d9) : le tracé d'une icône (attribut `d` d'un path SVG),
# affiché en icône dans les grilles et les listes ; mot-clé standard, valeur libre.
STRING_FORMATS = frozenset({"date", "date-time", "svg-path"})
# Séparateur des chemins affichés : « FR+web \u203a paliers[2] \u203a reduction_pct ».
SEPARATOR = " \u203a "

_BaseDumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


class _ModelDumper(_BaseDumper):  # type: ignore[misc,valid-type]
    """Un texte sur plusieurs lignes (description) en bloc littéral `|`."""


def _str_representer(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_ModelDumper.add_representer(str, _str_representer)


def _join(path: str, name: str) -> str:
    return f"{path}{SEPARATOR}{name}" if path else name


def is_simple(schema: Any) -> bool:
    """Une propriété simple : chaîne (date, énumération comprises), entier,
    nombre ou booléen. Seules les propriétés simples peuvent former la clé.
    Un type qui n'est pas un texte (`[string, "null"]`, objet, nombre) n'est pas simple :
    chercher une liste dans l'ensemble levait `TypeError`, donc une erreur 500 et l'échec
    de la validation de l'espace (défaut D5 de la campagne du 24/12/2026)."""
    if not isinstance(schema, dict):
        return False
    kind = schema.get("type")
    return isinstance(kind, str) and kind in SIMPLE_TYPES


def _check_property(schema: Any, path: str) -> list[Problem]:
    if not isinstance(schema, dict):
        return [Problem(path, "property_invalid")]
    kind = schema.get("type")
    if not isinstance(kind, str) or kind not in PROPERTY_KEYWORDS:
        if kind is None and "$ref" in schema:
            # Une référence vers une définition (`$defs`), que l'éditeur visuel sait écrire :
            # un code à part pour que le message dise quoi faire (ticket c7407566, Gael :
            # « on verra ce que je dois faire pour corriger en lisant le message ») ; la
            # prise en charge des références reste à décider.
            return [_ref_problem(schema["$ref"], path)]
        return [Problem(path, "property_type_unsupported", "" if kind is None else str(kind))]
    return _check_kind(schema, kind, path)


def _check_kind(schema: dict[str, Any], kind: str, path: str) -> list[Problem]:
    if kind == "string":
        problems: list[Problem] = []
        fmt = schema.get("format")
        # Un format qui n'est pas un texte (`format: [date]`) est refusé, sans erreur 500.
        if fmt is not None and (not isinstance(fmt, str) or fmt not in STRING_FORMATS):
            problems.append(Problem(path, "property_format_unsupported", str(fmt)))
        if "enum" in schema:
            enum = schema["enum"]
            if (
                not isinstance(enum, list)
                or not enum
                or not all(isinstance(v, str) for v in enum)
                or len(set(enum)) != len(enum)
            ):
                problems.append(Problem(path, "property_enum_invalid"))
        return problems
    if kind == "object":
        return _check_object(schema, path)
    if kind == "array":
        items = schema.get("items")
        if not isinstance(items, dict):
            return [Problem(path, "property_items_missing")]
        return _check_property(items, f"{path}[]")
    return []


def _ref_problem(ref: Any, path: str) -> Problem:
    """Une référence est toujours refusée. Vers l'extérieur (adresse, fichier), elle a son
    propre code (faille H5) : rien n'est jamais cherché hors du modèle."""
    code = "property_ref_unsupported" if is_local_ref(ref) else "property_ref_external"
    return Problem(path, code, str(ref))


def _keyword_problems(
    schema: dict[str, Any], path: str, allowed: frozenset[str] | None = None
) -> list[Problem]:
    """Les mots-clés hors de la liste blanche du schéma (`schema_guard`), et un `pattern`
    que RE2 n'évalue pas en temps linéaire (faille H5)."""
    allowed = keywords_of(schema) if allowed is None else allowed
    problems = [
        _ref_problem(schema[key], path)
        if key == "$ref"
        else Problem(path, "property_keyword_unsupported", key)
        for key in unsupported_keywords(schema, allowed)
    ]
    if "pattern" in schema and "pattern" in allowed and compiled_pattern(schema["pattern"]) is None:
        problems.append(Problem(path, "property_pattern_invalid", str(schema["pattern"])))
    return problems


def _whitelist_problems(
    schema: Any, path: str, allowed: frozenset[str] | None = None
) -> list[Problem]:
    """`_keyword_problems` à toute profondeur, le schéma avant ses propriétés. Un schéma
    sans type pris en charge est laissé à `check_property`, qui le refuse."""
    if not isinstance(schema, dict):
        return []
    kind = schema.get("type")
    if allowed is None and (not isinstance(kind, str) or kind not in PROPERTY_KEYWORDS):
        return []
    problems = _keyword_problems(schema, path, allowed)
    if kind == "object" and isinstance(schema.get("properties"), dict):
        for name, sub in schema["properties"].items():
            problems.extend(_whitelist_problems(sub, _join(path, str(name))))
    elif kind == "array" and isinstance(schema.get("items"), dict):
        problems.extend(_whitelist_problems(schema["items"], f"{path}{ITEMS}"))
    return problems


def _meta_problems(schema: Any, path: str) -> list[Problem]:
    """Les mots-clés admis dont la valeur ne suit pas le méta-schéma 2020-12
    (`minimum: "5"`, `multipleOf: 0`…), nommés à leur place."""
    problems = []
    for field, keyword in invalid_keywords(schema):
        where = path
        for part in field:
            where = where + ITEMS if part == ITEMS else _join(where, part)
        if keyword == SCHEMA_TOO_DEEP:
            problems.append(Problem(where, SCHEMA_TOO_DEEP, str(MAX_SCHEMA_DEPTH)))
        else:
            problems.append(Problem(where, "property_keyword_invalid", keyword))
    return problems


def _too_deep(schema: Any, path: str) -> list[Problem]:
    """Le refus d'un schéma trop imbriqué (défaut D15), avant tout contrôle qui le
    parcourrait par récursion : sur quelques milliers de niveaux, ces contrôles épuisaient
    la pile de Python."""
    if not schema_too_deep(schema):
        return []
    return [Problem(path, SCHEMA_TOO_DEEP, str(MAX_SCHEMA_DEPTH))]


def check_property(schema: Any, path: str) -> list[Problem]:
    """Les problèmes de forme d'une propriété (types et formats acceptés par un modèle de
    référentiel) ; sert aussi aux types de la cartographie et au modèle des définitions.
    Un schéma trop imbriqué n'a que ce refus."""
    return _too_deep(schema, path) or _check_property(schema, path)


def property_keyword_problems(schema: Any, path: str) -> list[Problem]:
    """Les problèmes des mots-clés d'une propriété, à toute profondeur (faille H5) : hors
    de la liste blanche, `$ref`, motif hors RE2, valeur hors du méta-schéma. Sans effet à la
    validation, ils ne bloquent que l'écriture du modèle. La valeur des mots-clés ne se juge
    que sur une propriété bien formée : sinon, le problème de forme le dit déjà (un
    schéma trop imbriqué, par `check_property`)."""
    if schema_too_deep(schema):
        return []
    problems = _whitelist_problems(schema, path)
    if not _check_property(schema, path):
        problems.extend(_meta_problems(schema, path))
    return problems


def _check_object(schema: dict[str, Any], path: str) -> list[Problem]:
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return [Problem(path, "object_without_properties")]
    problems: list[Problem] = []
    for name, sub in properties.items():
        problems.extend(_check_property(sub, _join(path, str(name))))
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(r, str) for r in required):
        problems.append(Problem(path, "required_invalid"))
    else:
        for name in required:
            if name not in properties:
                problems.append(Problem(_join(path, name), "required_unknown"))
    return problems


def _check_tags(tags: Any) -> list[Problem]:
    if tags is None:
        return []
    if not isinstance(tags, list) or not all(
        isinstance(t, str) and t.strip() == t and 0 < len(t) <= MAX_TAG_LENGTH for t in tags
    ):
        return [Problem(TAGS_KEYWORD, "tags_invalid")]
    if len({t.casefold() for t in tags}) != len(tags):
        return [Problem(TAGS_KEYWORD, "tags_duplicate")]
    return []


def check_model(model: Any) -> list[Problem]:
    """Les problèmes de forme du modèle (liste vide : modèle lisible, ses valeurs peuvent
    s'écrire). L'écriture du modèle lui-même passe par `check_model_to_write`."""
    if not isinstance(model, dict) or model.get("type") != "object":
        return [Problem("", "model_not_object")]
    deep = _too_deep(model, "")
    if deep:
        return deep
    problems = _check_object(model, "")
    problems.extend(_check_constraints(model))
    raw_properties = model.get("properties")
    properties: dict[str, Any] = raw_properties if isinstance(raw_properties, dict) else {}
    raw_required = model.get("required")
    required: list[Any] = raw_required if isinstance(raw_required, list) else []
    problems.extend(_check_tags(model.get(TAGS_KEYWORD)))
    if not isinstance(model.get(INTERNAL_KEYWORD, False), bool):
        problems.append(Problem(INTERNAL_KEYWORD, "internal_invalid"))
    problems.extend(_check_label(model, properties))
    key = model.get(KEY_KEYWORD)
    if (
        not isinstance(key, list)
        or not key
        or not all(isinstance(k, str) for k in key)
        or len(set(key)) != len(key)
    ):
        problems.append(Problem(KEY_KEYWORD, "key_invalid"))
        return problems
    for name in key:
        prop = properties.get(name)
        where = _join(KEY_KEYWORD, name)
        if prop is None:
            problems.append(Problem(where, "key_property_unknown"))
        elif not is_simple(prop):
            problems.append(Problem(where, "key_property_not_simple"))
        elif name not in required:
            problems.append(Problem(where, "key_property_optional"))
    return problems


def model_keyword_problems(model: Any) -> list[Problem]:
    """Les problèmes des mots-clés du modèle (faille H5), la racine comprise : elle est
    elle-même un schéma, appliqué à chaque valeur. Signalés sans bloquer par la publication,
    ils ne refusent que l'écriture du modèle. Un modèle trop imbriqué n'a que le refus
    de `check_model`."""
    if not isinstance(model, dict) or model.get("type") != "object" or schema_too_deep(model):
        return []
    problems = _whitelist_problems(model, "", MODEL_KEYWORDS)
    if not _check_object(model, ""):
        problems.extend(_meta_problems(model, ""))
    return problems


def check_model_to_write(model: Any) -> list[Problem]:
    """Les problèmes d'un modèle qu'on enregistre (aperçu et enregistrement du modèle) :
    sa forme, puis ses mots-clés."""
    return check_model(model) + model_keyword_problems(model)


def _check_label(model: dict[str, Any], properties: dict[str, Any]) -> list[Problem]:
    """Le label suit la règle de la clé (propriété de premier niveau, simple), sans
    l'obligation : une valeur dont le label est vide montre sa clé (ticket 16802124).
    Une propriété supprimée ou renommée sans que `x-label` suive est refusée ici, comme
    pour la clé : l'écran fait suivre le renommage, l'agent réécrit `x-label`."""
    if LABEL_KEYWORD not in model:
        return []
    label = model[LABEL_KEYWORD]
    if not isinstance(label, str) or not label:
        return [Problem(LABEL_KEYWORD, "label_invalid")]
    where = _join(LABEL_KEYWORD, label)
    if label not in properties:
        return [Problem(where, "label_property_unknown")]
    if not is_simple(properties[label]):
        return [Problem(where, "label_property_not_simple")]
    return []


# --- Contrainte d'un champ vers un référentiel (ticket f3363062) ---------------------------
# Le mot-clé vit sur le schéma du champ, dans le modèle, et non dans le fichier d'extension
# comme les liens de la cartographie (`cartographie/referentiel_links.py`) : écart voulu, le
# ticket demande la contrainte « sur le champ, dans le modèle du référentiel », à toute
# profondeur. Elle suit ainsi un renommage dans l'éditeur visuel sans règle de plus, et un
# champ des éléments d'une liste (Clients > Subscriptions > Plan) se règle comme un autre.


def walk_fields(schema: Any, parts: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    """Chaque champ sous `schema`, à toute profondeur : (chemin, schéma du champ). Les
    éléments d'un tableau sont le segment `ITEMS` : (« Subscriptions », « [] », « Plan »)."""
    if not isinstance(schema, dict):
        return
    if schema.get("type") == "object" and isinstance(schema.get("properties"), dict):
        for name, sub in schema["properties"].items():
            yield (*parts, str(name)), sub
            yield from walk_fields(sub, (*parts, str(name)))
    elif schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        yield (*parts, ITEMS), schema["items"]
        yield from walk_fields(schema["items"], (*parts, ITEMS))


def shown_path(parts: tuple[str, ...]) -> str:
    """« Subscriptions[] > Plan » : la forme des chemins des problèmes du modèle."""
    out = ""
    for part in parts:
        out = out + ITEMS if part == ITEMS else _join(out, part)
    return out


def constrained_fields(model: Any) -> list[tuple[tuple[str, ...], str, dict[str, Any]]]:
    """Les champs contraints bien formés : (chemin, référentiel visé, schéma du champ). Un
    mot-clé mal formé n'y est pas : `check_model` le refuse."""
    out = []
    for parts, schema in walk_fields(model):
        if not isinstance(schema, dict) or CONSTRAINT_KEYWORD not in schema:
            continue
        target = schema[CONSTRAINT_KEYWORD]
        if is_valid_slug(target) and is_simple(schema) and "enum" not in schema:
            out.append((parts, str(target), schema))
    return out


def _check_constraints(model: dict[str, Any]) -> list[Problem]:
    problems = []
    for parts, schema in walk_fields(model):
        if not isinstance(schema, dict) or CONSTRAINT_KEYWORD not in schema:
            continue
        target = schema[CONSTRAINT_KEYWORD]
        where = shown_path(parts)
        if not is_valid_slug(target):
            problems.append(Problem(where, "constraint_invalid", str(target)))
        elif not is_simple(schema):
            # « pour un champ simple » (ticket f3363062) : une clé de référentiel est simple.
            problems.append(Problem(where, "constraint_not_simple", target))
        elif "enum" in schema:
            # Décision validée par Gael (ticket f3363062) : pas d'`enum` ET de contrainte,
            # sinon deux listes de valeurs divergent ; Gael retire lui-même ses `enum`.
            problems.append(Problem(where, "constraint_with_enum", target))
    return problems


def validate_model(model: Any) -> dict[str, Any]:
    """Le modèle s'il est bien formé ; sinon ReferentielError « model_invalid ». Sert à
    chaque écriture du référentiel, valeurs seules comprises : ses mots-clés, eux, se
    contrôlent avant l'écriture du modèle (`constraints.validate_model_targets`)."""
    problems = check_model(model)
    if problems:
        raise ReferentielError("model_invalid", problems=problems)
    assert isinstance(model, dict)
    return model


def model_key(model: dict[str, Any]) -> list[str]:
    key = model.get(KEY_KEYWORD)
    return [str(k) for k in key] if isinstance(key, list) else []


def model_label(model: dict[str, Any]) -> str | None:
    """La propriété qui sert de label (`x-label`) ; None sans label ou s'il est mal
    formé (la clé s'affiche alors, ticket 16802124)."""
    label = model.get(LABEL_KEYWORD)
    return label if isinstance(label, str) and label else None


def model_tags(model: dict[str, Any]) -> list[str]:
    """Les tags du référentiel (liste vide sans tags, ou s'ils sont mal formés)."""
    tags = model.get(TAGS_KEYWORD)
    return [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []


def model_internal(model: dict[str, Any]) -> bool:
    """Le référentiel est-il à usage interne de l'application (`x-interne: true`) ?"""
    return model.get(INTERNAL_KEYWORD) is True


def load_model(text: str | bytes) -> Any:
    """Lit un modèle YAML (sans conversion implicite des dates). Lève
    ReferentielError « model_unreadable » si le texte est illisible."""
    try:
        model = load_schema(text)
        # Ticket f19d34e8 : un modèle hors JSON (`!!binary`, `!!set`, alias récursif)
        # est illisible ici, pas au rangement de ses faits en base.
        check_json_types(model)
    except SchemaReadError as exc:
        raise ReferentielError("model_unreadable", detail=str(exc)) from None
    return model


def dump_model(model: dict[str, Any]) -> str:
    """Le modèle en YAML, propriétés dans l'ordre de déclaration : même modèle,
    mêmes octets."""
    return yaml.dump(
        model,
        Dumper=_ModelDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1_000_000,
    )
