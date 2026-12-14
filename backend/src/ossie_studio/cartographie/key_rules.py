"""Identifiants générés (epic d7de066e, ticket 02199190) : la clé d'un objet de la
cartographie calculée par une règle JSLT, évaluée par le moteur urban-json.

Ossie-studio ajoute trois fonctions au moteur (« sequence, object et type sont des fonctions
que nous allons ajouter dans ossie », Gael, 10/12/2026), sans rien changer à urban-json :

- `sequence("<nom>")` : tire le numéro suivant du compteur nommé (`key_counters`), **à
  chaque appel**, et le rend en texte (« 1 », « 2 »…), pour se composer tel quel avec
  `padleft`, qui n'accepte qu'un texte. Sans argument : le compteur commun
  (`COMMON_COUNTER`). En aperçu, rend le numéro fictif `PREVIEW_NUMBER` et ne tire rien ;
- `object(<clé>, <type facultatif>)` : l'objet de la cartographie désigné par la clé, tel
  qu'il est dans la vue de la personne (publié et son brouillon). Avec un type : l'objet de
  ce type. Avec `null` : la clé est cherchée dans tous les types ; trouvée dans plusieurs,
  refus qui les nomme (une clé n'est unique que dans son type : on n'en choisit pas un en
  silence). Une désignation `type/CLÉ` (l'extrémité d'une relation) vaut objet de ce type
  (ticket bf0709ed) ;
- `type()` : le type de l'objet en cours d'évaluation (`slug`, `title`, `archimate`,
  `trigram` : la valeur de `x-trigram`).

**Ce que voit la règle** (`object_record`) : l'objet comme une condition d'affichage le voit
(`property_conditions.record_of`) — ses propriétés à la racine et ses champs de base `cle`,
`nom`, `documentation` —, plus `type` et, pour une relation, `source` et `cible` telles
qu'écrites. `object()` rend un objet sous la même forme. Lire une propriété absente ou vide
d'un objet rendu par `object()` ou `type()` est un refus qui la nomme (un type sans
trigramme, une application sans `trigram`), jamais une valeur vide qui donnerait une clé
tronquée. `trydefault(…, repli)` le rattrape si la règle prévoit un repli.

**Évaluation dans le processus d'évaluation** (règle de sécurité, ticket f285aac7) : la
formule est écrite par une personne, elle ne s'évalue jamais dans le processus du serveur.
Ce processus n'a ni la base ni la vue : quand la formule demande un objet ou un numéro qu'il
n'a pas, il s'arrête et le dit (`("need", …)`) ; le serveur le cherche (vue, compteur) et
relance l'évaluation avec ce qu'il a déjà trouvé (`run_rule`). Un numéro tiré pour un essai
qui échoue ensuite n'est pas rendu (trou admis, décision de Gael).

**Template d'un import** (ticket b2dbad17) : les trois fonctions servent aussi au template
d'un import vers un type de la cartographie (`run_lines`, en fin de module) ; `type()` y rend
le type visé par l'import, et un refus est l'erreur de la ligne dans la trace d'import.

Limite de la grammaire d'urban-json 0.9.0, constatée le 11/12/2026 : la lecture d'une
propriété sur le résultat d'une fonction (`type().trigram`, `object($.source, null).trigram`)
n'est pas acceptée ; elle s'écrit `get(type(), "trigram")`. De même `concat` joint les
éléments d'un tableau (`concat([a, "-", b])`) et `slugify` met en minuscules. Question posée
à Gael ; rien n'est changé dans urban-json.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from urban_json import FunctionRegistry, JsltError

from ossie_studio import jslt_sandbox
from ossie_studio.cartographie.model import (
    CartoObject,
    CartoType,
    is_empty,
    is_valid_key,
    object_ref,
    split_ref,
)
from ossie_studio.imports.jslt_engine import (
    EvaluationError,
    Template,
    TemplateSyntaxError,
    UnsupportedConstructError,
    compile_template,
    evaluate,
    function_registry,
    parse_ast,
)
from ossie_studio.imports.jslt_profile import unknown_functions

if TYPE_CHECKING:
    from ossie_studio.cartographie.key_counters import Counters
    from ossie_studio.cartographie.space import Cartographie

SEQUENCE, OBJECT, TYPE = "sequence", "object", "type"
FUNCTIONS = (SEQUENCE, OBJECT, TYPE)
# Le compteur de `sequence()` sans argument.
COMMON_COUNTER = "commun"
# Le numéro que rend `sequence` en aperçu : jamais tiré par un compteur (le premier tirage
# rend 1), il garde une clé de la forme attendue (`FLX-00000`) et passe une conversion
# `#integer` comme un vrai numéro.
PREVIEW_NUMBER = "0"
MAX_COUNTER_NAME = 100
# Même borne que les champs calculés et les imports.
BUDGET = 100_000
# Délai d'une évaluation dans le processus d'évaluation (ticket f285aac7).
RULE_SECONDS = 3.0
# Allers-retours d'une évaluation (chaque objet cherché, chaque numéro tiré en est un) :
# une règle ordinaire en fait deux ou trois.
MAX_ROUNDS = 64
# Longueur maximale d'une formule (une règle tient en une ligne ou quelques-unes).
MAX_RULE_LENGTH = 4000

# Codes des refus (traduits à l'écran : `cartoProblem_<code>`, avec `detail`).
SYNTAX = "key_rule_syntax"
FUNCTION_UNKNOWN = "key_rule_function_unknown"
TOO_LONG = "key_rule_too_long"
OBJECT_KEY = "key_rule_object_key"
OBJECT_NOT_FOUND = "key_rule_object_not_found"
OBJECT_AMBIGUOUS = "key_rule_object_ambiguous"
OBJECT_FORBIDDEN = "key_rule_object_forbidden"
TYPE_UNKNOWN = "key_rule_type_unknown"
PROPERTY_MISSING = "key_rule_property_missing"
TYPE_TRIGRAM_MISSING = "key_rule_type_trigram_missing"
COUNTER_NAME = "key_rule_counter_name"
EMPTY = "key_rule_empty"
NOT_TEXT = "key_rule_not_text"
EVALUATION = "key_rule_evaluation"
UNAVAILABLE = "key_rule_unavailable"
COUNTERS_UNAVAILABLE = "key_rule_counters_unavailable"
TOO_MANY_CALLS = "key_rule_too_many_calls"
# Import : les clés tirées pour une ligne sont toutes déjà prises dans le type (`de668dcc`).
KEYS_TAKEN = "key_rule_keys_taken"
# Aucune formule (règle active sans formule à l'enregistrement, aperçu sans formule ;
# ticket 7734ac1c).
FORMULA_REQUIRED = "key_rule_formula_required"

# Le message de chaque refus, en français, pour l'agent et le journal (l'écran traduit le
# code). `{detail}` : ce que le refus nomme.
MESSAGES = {
    SYNTAX: "la formule ne s'analyse pas : {detail}",
    FUNCTION_UNKNOWN: "fonction inconnue : {detail}",
    TOO_LONG: "formule trop longue : {detail} caractères au plus",
    OBJECT_KEY: "object() attend une clé (un texte non vide) ; reçu {detail}",
    OBJECT_NOT_FOUND: "aucun objet de clé {detail} dans la cartographie",
    OBJECT_AMBIGUOUS: (
        "la clé {detail} existe dans plusieurs types : préciser le type dans object(clé, type)"
    ),
    OBJECT_FORBIDDEN: (
        "l'objet {detail} ne peut pas être consulté : ses propriétés ne sont pas lues"
    ),
    TYPE_UNKNOWN: "le type {detail} n'existe pas dans la cartographie",
    PROPERTY_MISSING: "propriété absente ou vide : {detail}",
    TYPE_TRIGRAM_MISSING: "le type {detail} n'a pas de trigramme (x-trigram)",
    COUNTER_NAME: "sequence() attend un nom de compteur (un texte non vide) ; reçu {detail}",
    EMPTY: "la formule rend une clé vide",
    NOT_TEXT: "la formule doit rendre un texte ; elle rend {detail}",
    EVALUATION: "la formule ne s'évalue pas : {detail}",
    UNAVAILABLE: "évaluation impossible : {detail}",
    COUNTERS_UNAVAILABLE: "compteurs indisponibles : aucun numéro ne peut être tiré",
    TOO_MANY_CALLS: (
        "trop d'objets cherchés ou de numéros tirés par une seule évaluation (au plus {detail})"
    ),
    FORMULA_REQUIRED: "aucune formule : une règle active en demande une",
    KEYS_TAKEN: (
        "la clé {detail} est déjà prise dans le type, et les numéros suivants aussi : "
        "l'objet existant n'est pas modifié"
    ),
}


class KeyRuleError(Exception):
    """Une règle de clé qui ne donne pas de clé : le code du refus et ce qu'il nomme."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code, self.detail = code, detail
        self.message = MESSAGES.get(code, code).format(detail=detail)
        super().__init__(self.message)

    def payload(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail, "message": self.message}


# --- Ce que voit la règle -------------------------------------------------------------------


def object_record(obj: CartoObject) -> dict[str, Any]:
    """L'objet tel que le voit une règle, et tel que le rend `object()` : champs de base,
    puis propriétés à la racine (une propriété l'emporte sur un champ de base de même nom,
    comme pour une condition d'affichage)."""
    record: dict[str, Any] = {
        "cle": obj.key,
        "type": obj.type,
        "nom": obj.name,
        "documentation": obj.documentation,
    }
    if obj.source is not None:
        record["source"] = obj.source
    if obj.target is not None:
        record["cible"] = obj.target
    record.update(obj.properties)
    return record


def type_record(ctype: CartoType) -> dict[str, Any]:
    """Le type tel que le rend `type()` : `trigram` est la valeur de `x-trigram`."""
    return {
        "slug": ctype.slug,
        "title": ctype.title,
        "archimate": ctype.archimate,
        "trigram": ctype.trigram or "",
    }


def type_label(ctype: CartoType) -> str:
    return f"{ctype.title} ({ctype.slug})" if ctype.title else ctype.slug


# Ce que le serveur a trouvé pour `object(clé, type)` : l'objet (forme `object_record`) et
# son libellé, ou le refus.
Found = tuple[str, Any, str]


def find_object(
    space: Cartographie,
    key: str,
    type_slug: str | None,
    visible: Callable[[str], bool] | None = None,
) -> Found:
    """`object(key, type_slug)` dans la vue : `("ok", objet, libellé)` ou
    `("error", code, détail)`. `visible` : la personne peut-elle consulter la fiche de cet
    objet (`CartoVisibility.ref`) ? Sinon ses propriétés ne sortent pas par une règle
    (ticket 11e4a372 : consulter la fiche est interdit, la voir dans une liste ne l'est
    pas — la clé ambiguë peut donc nommer les types qui la portent).

    Sans type, une désignation `type/CLÉ` (l'extrémité d'une relation telle que l'écran
    l'écrit, ticket bf0709ed) désigne l'objet de ce type : une clé ne contient jamais `/`."""
    if type_slug is None:
        designated_type, designated_key = split_ref(key)
        if designated_type:
            type_slug, key = designated_type, designated_key
    if type_slug is not None:
        if type_slug not in space.types:
            return ("error", TYPE_UNKNOWN, type_slug)
        found = space.objects.get(object_ref(type_slug, key))
        if found is None:
            return ("error", OBJECT_NOT_FOUND, f"{key} (type {type_slug})")
        obj = found[1]
    else:
        holders = sorted(ref for ref, (_p, o) in space.objects.items() if o.key == key)
        if not holders:
            return ("error", OBJECT_NOT_FOUND, key)
        if len(holders) > 1:
            types = ", ".join(space.objects[ref][1].type for ref in holders)
            return ("error", OBJECT_AMBIGUOUS, f"{key} ({types})")
        obj = space.objects[holders[0]][1]
    if visible is not None and not visible(obj.ref):
        return ("error", OBJECT_FORBIDDEN, obj.ref)
    return ("ok", object_record(obj), obj.ref)


# --- Le registre du moteur, et l'évaluation d'un tour (processus d'évaluation) --------------


class _Need(Exception):
    """La formule demande ce que le processus d'évaluation n'a pas : un objet ou un numéro.
    Pas une `JsltError` : `trydefault` ne doit pas le rattraper."""

    def __init__(self, *what: Any) -> None:
        super().__init__(*what)
        self.what = what


class _Refused(JsltError):
    """Un refus nommé levé par une des trois fonctions ; une `JsltError`, que `trydefault`
    rattrape (une règle peut prévoir un repli)."""

    def __init__(self, code: str, detail: str) -> None:
        self.code, self.detail = code, detail
        super().__init__(MESSAGES.get(code, code).format(detail=detail))


@dataclass
class _Round:
    """Ce que sait un tour d'évaluation : le type, les objets et numéros déjà trouvés par
    le serveur, et ce qui a été consommé."""

    type_info: Mapping[str, Any]
    objects: Mapping[tuple[str, str | None], Found]
    draws: Mapping[str, list[int]]
    preview: bool
    used: dict[str, int] = field(default_factory=dict)
    refused: list[_Refused] = field(default_factory=list)

    def refuse(self, code: str, detail: str) -> _Refused:
        refusal = _Refused(code, detail)
        self.refused.append(refusal)
        return refusal


_ROUND: ContextVar[_Round] = ContextVar("key_rule_round")


class _Strict(dict[str, Any]):
    """Un objet rendu par `object()` ou `type()` : lire une propriété absente ou vide est
    un refus qui la nomme (`get(type(), "trigram")` sur un type sans trigramme)."""

    def __init__(self, data: Mapping[str, Any], owner: str, *, is_type: bool = False) -> None:
        super().__init__(data)
        self._owner, self._is_type = owner, is_type

    def get(self, key: Any, default: Any = None) -> Any:
        value = super().get(key, default)
        if is_empty(value):
            state = _ROUND.get()
            if self._is_type and key == "trigram":
                raise state.refuse(TYPE_TRIGRAM_MISSING, self._owner)
            raise state.refuse(PROPERTY_MISSING, f"{key} ({self._owner})")
        return value


def _shown(value: Any) -> str:
    return "null" if value is None else repr(value)


def _sequence(ctx: Any, name: Any = None) -> str:
    state = _ROUND.get()
    if name is None:
        name = COMMON_COUNTER
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_COUNTER_NAME:
        raise state.refuse(COUNTER_NAME, _shown(name))
    name = name.strip()
    if state.preview:
        return PREVIEW_NUMBER
    index = state.used.get(name, 0)
    drawn = state.draws.get(name, [])
    if index >= len(drawn):
        raise _Need(SEQUENCE, name)
    state.used[name] = index + 1
    return str(drawn[index])


def _object(ctx: Any, key: Any = None, type_slug: Any = None) -> _Strict:
    state = _ROUND.get()
    if not isinstance(key, str) or not key.strip():
        raise state.refuse(OBJECT_KEY, _shown(key))
    if type_slug is not None and (not isinstance(type_slug, str) or not type_slug.strip()):
        raise state.refuse(TYPE_UNKNOWN, _shown(type_slug))
    lookup = (key.strip(), type_slug.strip() if isinstance(type_slug, str) else None)
    found = state.objects.get(lookup)
    if found is None:
        raise _Need(OBJECT, *lookup)
    if found[0] != "ok":
        raise state.refuse(found[1], found[2])
    return _Strict(found[1], found[2])


def _type(ctx: Any) -> _Strict:
    state = _ROUND.get()
    info = state.type_info
    label = f"{info.get('title')} ({info.get('slug')})" if info.get("title") else info.get("slug")
    return _Strict(info, str(label), is_type=True)


_DESCRIPTIONS: dict[str, tuple[Callable[..., Any], str, str]] = {
    SEQUENCE: (
        _sequence,
        "Tire le numéro suivant du compteur nommé (à chaque appel), en texte ; sans nom, le "
        "compteur commun. En aperçu : 0, sans rien tirer",
        "Draws the next number of the named counter (on every call), as text; without a name, "
        "the common counter. In preview: 0, nothing drawn",
    ),
    OBJECT: (
        _object,
        "L'objet de la cartographie désigné par sa clé (et son type, ou null : tous les "
        'types) ; lire une propriété : get(object(clé, null), "propriété")',
        "The map object with this key (and type, or null: any type); read a property: "
        'get(object(key, null), "property")',
    ),
    TYPE: (
        _type,
        "Le type de l'objet en cours : slug, title, archimate, trigram (x-trigram) ; "
        'get(type(), "trigram")',
        "The type of the current object: slug, title, archimate, trigram (x-trigram); "
        'get(type(), "trigram")',
    ),
}


def _key_registry() -> FunctionRegistry:
    """Le registre des imports (cœur d'urban-json, conversion stricte), plus les trois
    fonctions d'Ossie-studio."""
    base = function_registry()
    registry = FunctionRegistry()
    for name in base.names():
        info = base.describe(name)
        if info is None:
            continue
        registry.register(
            name,
            info.function,
            info.path_args,
            info.description,
            lazy_args=info.lazy_args,
            description_en=info.description_en,
            doc=info.doc,
        )
    for name, (function, description, description_en) in _DESCRIPTIONS.items():
        registry.register(name, function, (), description, description_en=description_en)
    return registry


_REGISTRY = _key_registry()


def key_registry() -> FunctionRegistry:
    """Le registre des règles de clé (et des templates d'import qui s'en servent) : le
    catalogue de l'éditeur en dérive."""
    return _REGISTRY


def compile_rule(source: str) -> Template:
    """La formule compilée ; `KeyRuleError` si elle est trop longue, ne s'analyse pas ou
    appelle une fonction inconnue."""
    if len(source) > MAX_RULE_LENGTH:
        raise KeyRuleError(TOO_LONG, str(MAX_RULE_LENGTH))
    try:
        ast = parse_ast(source)
    except TemplateSyntaxError as exc:
        # Le message du moteur porte déjà la ligne et la colonne.
        raise KeyRuleError(SYNTAX, exc.message) from None
    except UnsupportedConstructError as exc:
        raise KeyRuleError(SYNTAX, exc.message) from None
    violations = unknown_functions(ast, _REGISTRY)
    if violations:
        raise KeyRuleError(
            FUNCTION_UNKNOWN, ", ".join(sorted({v.detail or v.construct for v in violations}))
        )
    return Template(source, ast)


def rule_problem(source: str) -> KeyRuleError | None:
    """Le refus d'une formule à l'enregistrement (vide, trop longue, illisible, fonction
    inconnue), None si elle se compile."""
    if not source.strip():
        return KeyRuleError(EMPTY)
    try:
        compile_rule(source)
    except KeyRuleError as exc:
        return exc
    return None


Outcome = tuple[Any, ...]


def evaluate_round(
    source: str,
    record: Mapping[str, Any],
    type_info: Mapping[str, Any],
    objects: Mapping[tuple[str, str | None], Found],
    draws: Mapping[str, list[int]],
    preview: bool,
) -> Outcome:
    """Un tour d'évaluation (DANS le processus d'évaluation : `jslt_jobs.key_rule`) :
    `("ok", valeur)`, `("error", code, détail)`, ou `("need", "object", clé, type)` /
    `("need", "sequence", nom)` quand la formule demande ce que le tour n'a pas."""
    try:
        template = compile_rule(source)
    except KeyRuleError as exc:
        return ("error", exc.code, exc.detail)
    state = _Round(type_info, objects, draws, preview)
    token = _ROUND.set(state)
    try:
        value = evaluate(template, dict(record), BUDGET, registry=_REGISTRY)
    except _Need as need:
        return ("need", *need.what)
    except EvaluationError as exc:
        message = exc.message or exc.code
        for refusal in reversed(state.refused):
            if str(refusal) == message:
                return ("error", refusal.code, refusal.detail)
        if exc.code == "conversion":
            message = f"conversion impossible en {exc.expected}" + (
                f" ({exc.path})" if exc.path else ""
            )
        return ("error", EVALUATION, message)
    finally:
        _ROUND.reset(token)
    # Seul un texte ou un nombre fait une clé : le reste ne traverse pas le tube.
    if value is not None and (isinstance(value, bool) or not isinstance(value, str | int | float)):
        return ("error", NOT_TEXT, type(value).__name__)
    return ("ok", value)


# --- Côté serveur : les tours, les objets cherchés et les numéros tirés ---------------------

Finder = Callable[[str, str | None], Found]
Runner = Callable[[tuple[Any, ...]], Outcome]


def _sandbox(args: tuple[Any, ...]) -> Outcome:
    try:
        outcome: Outcome = jslt_sandbox.run("key_rule", args, RULE_SECONDS)
    except jslt_sandbox.SandboxError as exc:
        raise KeyRuleError(UNAVAILABLE, exc.message) from None
    return outcome


def run_rule(
    source: str,
    record: Mapping[str, Any],
    type_info: Mapping[str, Any],
    *,
    find: Finder,
    counters: Counters | None,
    preview: bool,
    runner: Runner = _sandbox,
) -> str:
    """La clé que donne la formule pour cet objet. `preview` : `sequence` rend le numéro
    fictif et ne tire rien ; sinon chaque appel tire un numéro de `counters` (None : refus
    `key_rule_counters_unavailable`). Bloquant (processus d'évaluation, tirages) : à
    appeler depuis un fil. `KeyRuleError` si la formule ne donne pas de clé."""
    objects: dict[tuple[str, str | None], Found] = {}
    draws: dict[str, list[int]] = {}
    for _round in range(MAX_ROUNDS):
        outcome = runner((source, dict(record), dict(type_info), objects, draws, preview))
        kind = outcome[0]
        if kind == "ok":
            return _key_text(outcome[1])
        if kind == "error":
            raise KeyRuleError(str(outcome[1]), str(outcome[2]))
        if outcome[1] == OBJECT:
            key, type_slug = outcome[2], outcome[3]
            objects[(key, type_slug)] = find(key, type_slug)
        else:
            if counters is None:
                raise KeyRuleError(COUNTERS_UNAVAILABLE)
            name = outcome[2]
            draws.setdefault(name, []).append(counters.draw(name))
    raise KeyRuleError(TOO_MANY_CALLS, str(MAX_ROUNDS))


def _key_text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        if value is None:
            raise KeyRuleError(EMPTY)
        raise KeyRuleError(NOT_TEXT, type(value).__name__)
    text = str(value)
    if not text.strip():
        raise KeyRuleError(EMPTY)
    return text


@dataclass(frozen=True)
class Preview:
    """L'aperçu d'une règle : la clé (numéros fictifs) et si elle a la forme d'une clé
    d'objet, ou le refus."""

    key: str | None
    error: KeyRuleError | None

    def payload(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "key_valid": self.key is not None and is_valid_key(self.key),
            "preview_number": PREVIEW_NUMBER,
            "error": self.error.payload() if self.error is not None else None,
        }


def preview_rule(
    space: Cartographie,
    ctype: CartoType,
    source: str,
    obj: CartoObject,
    *,
    visible: Callable[[str], bool] | None = None,
    runner: Runner = _sandbox,
) -> Preview:
    """La clé que donnerait la formule pour cet objet, sans tirer aucun numéro (bloquant :
    à appeler depuis un fil). Sans formule : le refus `key_rule_formula_required`."""
    if not source.strip():
        return Preview(None, KeyRuleError(FORMULA_REQUIRED))
    try:
        key = run_rule(
            source,
            object_record(obj),
            type_record(ctype),
            find=lambda key, type_slug: find_object(space, key, type_slug, visible),
            counters=None,
            preview=True,
            runner=runner,
        )
    except KeyRuleError as exc:
        return Preview(None, exc)
    return Preview(key, None)


# --- Le template d'un import vers un type de la cartographie (ticket b2dbad17) -------------
#
# Gael (11/12/2026) : « dans les imports quand on calcule le template jslt pour gérer l'import,
# on place la formule dans le template. le reste c est la procedure d'import qui gère. si la
# formule plante ca remonte une erreur dans la trace d'import. » Les trois fonctions servent
# donc aussi au template d'un import vers un type de la cartographie ; `type()` y rend le type
# visé par l'import. Même évaluation par tours que la règle d'un type, par lot de lignes :
# chaque tour envoie au processus d'évaluation les lignes qui attendent encore un objet ou
# un numéro, et le serveur les cherche entre deux tours. Ni règle du type, ni contrôle
# d'unicité, ni nouvel essai : la suite est celle de la procédure d'import, inchangée.

# Une ligne d'un lot : son document et les numéros déjà tirés pour elle (par compteur).
Line = tuple[Any, dict[str, list[int]]]
LinesRunner = Callable[[tuple[Any, ...]], list[Outcome]]


def uses_functions(source: str) -> bool:
    """Le template appelle-t-il `sequence`, `object` ou `type` ? Sinon l'import l'évalue
    exactement comme avant. Un template illisible : non (son refus vient de l'analyse)."""
    try:
        ast = parse_ast(source)
    except (TemplateSyntaxError, UnsupportedConstructError):
        return False
    return any(
        (v.detail or "").lower() in FUNCTIONS for v in unknown_functions(ast, function_registry())
    )


def evaluate_lines(
    source: str,
    lines: list[Line],
    objects: Mapping[tuple[str, str | None], Found],
    type_info: Mapping[str, Any],
    budget: int,
) -> list[Outcome]:
    """Un tour sur un lot de lignes d'un import (DANS le processus d'évaluation :
    `jslt_jobs.key_records`). Pour chaque ligne : `("ok", valeur)` ou
    `("error", code, message, chemin, attendu)`, la forme de `jslt_jobs.records` (un refus
    d'une des trois fonctions y porte le message du ticket 02199190), ou `("need", …)`
    quand la formule demande un objet ou un numéro que le tour n'a pas. Le template a été
    vérifié avant l'envoi (`check_template` avec `key_registry`)."""
    template = compile_template(source, _REGISTRY)
    out: list[Outcome] = []
    for document, draws in lines:
        state = _Round(type_info, objects, draws, preview=False)
        token = _ROUND.set(state)
        try:
            out.append(("ok", evaluate(template, document, budget, registry=_REGISTRY)))
        except _Need as need:
            out.append(("need", *need.what))
        except EvaluationError as exc:
            out.append(("error", exc.code, exc.message, exc.path, exc.expected))
        finally:
            _ROUND.reset(token)
    return out


def _line_error(code: str, detail: str = "") -> Outcome:
    return ("error", "evaluation", KeyRuleError(code, detail).message, None, None)


def run_lines(
    source: str,
    documents: list[Any],
    type_info: Mapping[str, Any],
    *,
    find: Finder,
    counters: Counters | None,
    budget: int,
    runner: LinesRunner,
    taken: TakenKeys | None = None,
) -> list[Outcome]:
    """Le template d'un import appliqué à un lot de lignes, par tours : un résultat par
    ligne, de la forme de `jslt_jobs.records`. Chaque appel de `sequence` tire un vrai
    numéro de `counters` (l'essai d'un import passe des compteurs en mémoire, qui ne
    tirent rien en base) ; None : la ligne est en erreur `key_rule_counters_unavailable`.
    Les numéros sont tirés dans l'ordre des lignes. Bloquant : à appeler depuis un fil.
    `jslt_sandbox.SandboxError` du `runner` remonte (le lot entier est en erreur).

    `taken` : les clés déjà prises dans le type visé ; une clé tirée qui en est une passe
    au numéro libre suivant (`_Lines.skip_taken`)."""
    lines = _Lines(source, documents, dict(type_info), find, counters, budget, runner)
    lines.rounds(list(range(len(documents))))
    if taken is not None:
        lines.skip_taken(taken)
    return [lines.out[i] for i in range(len(documents))]


@dataclass(frozen=True)
class TakenKeys:
    """Ce que l'import dit des clés de son type : la clé d'une ligne produite, si elle est
    déjà prise, et combien de clés tirées une ligne peut sauter en tout (`limit`)."""

    key_of: Callable[[Any], str | None]
    is_taken: Callable[[str], bool]
    limit: int


# Les numéros d'une ligne rejouée pour savoir si sa clé en dépend : assez loin de tout
# compteur réel pour donner une autre clé quand elle en dépend. Rien n'est tiré.
_PROBE_OFFSET = 1_000_000_000


@dataclass
class _Lines:
    """Un lot de lignes en cours d'évaluation : les objets cherchés, les numéros tirés par
    ligne (rejoués à chaque tour) et les résultats obtenus."""

    source: str
    documents: list[Any]
    type_info: dict[str, Any]
    find: Finder
    counters: Counters | None
    budget: int
    runner: LinesRunner
    objects: dict[tuple[str, str | None], Found] = field(default_factory=dict)
    draws: list[dict[str, list[int]]] = field(default_factory=list)
    out: dict[int, Outcome] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.draws = [{} for _ in self.documents]

    def _run(self, sent: list[Line]) -> list[Outcome]:
        return self.runner((self.source, sent, self.objects, self.type_info, self.budget))

    def rounds(self, pending: list[int]) -> None:
        """Évalue ces lignes jusqu'au bout, en tirant les numéros dans leur ordre."""
        for _round in range(MAX_ROUNDS):
            if not pending:
                return
            outcomes = self._run([(self.documents[i], self.draws[i]) for i in pending])
            waiting: list[int] = []
            for i, outcome in zip(pending, outcomes, strict=True):
                if outcome[0] != "need":
                    self.out[i] = outcome
                elif outcome[1] == OBJECT:
                    lookup = (outcome[2], outcome[3])
                    if lookup not in self.objects:
                        self.objects[lookup] = self.find(*lookup)
                    waiting.append(i)
                elif self.counters is None:
                    self.out[i] = _line_error(COUNTERS_UNAVAILABLE)
                else:
                    name = outcome[2]
                    self.draws[i].setdefault(name, []).append(self.counters.draw(name))
                    waiting.append(i)
            pending = waiting
        for i in pending:
            self.out[i] = _line_error(TOO_MANY_CALLS, str(MAX_ROUNDS))

    def _drew(self, i: int) -> bool:
        return self.out[i][0] == "ok" and any(self.draws[i].values())

    def skip_taken(self, taken: TakenKeys) -> None:
        """Décision de Gael (11/12/2026, `de668dcc` point 2) : quand `sequence` tire un
        numéro dont la clé existe déjà (objet saisi à la main), le compteur saute au numéro
        libre suivant, comme à la création depuis l'écran (`key_generation`). L'objet
        existant n'est jamais modifié.

        La première ligne dont la clé tirée est prise abandonne ses numéros (un trou, admis)
        et prend les suivants ; les lignes d'après se décalent d'autant, et les derniers
        numéros manquants sont tirés : les numéros restent dans l'ordre des lignes. Une
        ligne dont la clé ne dépend pas de ses numéros (rejouée avec d'autres, elle donne la
        même clé) garde sa clé : c'est la ligne qui la donne, et la procédure d'import met
        l'objet à jour comme avant. Au-delà de `limit` sauts, la ligne est en erreur
        (`key_rule_keys_taken`) plutôt que de modifier l'objet existant."""
        given: set[int] = set()  # lignes dont la clé ne dépend pas des numéros
        clashing = [
            i for i in range(len(self.documents)) if self._drew(i) and self._clash(i, taken)
        ]
        given.update(self._key_given(clashing, taken))
        start, skips = 0, 0
        while True:
            j = next(
                (
                    i
                    for i in range(start, len(self.documents))
                    if i not in given and self._drew(i) and self._clash(i, taken)
                ),
                None,
            )
            if j is None:
                return
            if j not in clashing:  # devenue prise après un décalage : pas encore rejouée
                clashing.append(j)
                if self._key_given([j], taken):
                    given.add(j)
                    continue
            if skips >= taken.limit:
                self.out[j] = _line_error(KEYS_TAKEN, str(taken.key_of(self.out[j][1])))
                start = j + 1
                continue
            skips += 1
            self._shift(j)
            start = j

    def _clash(self, i: int, taken: TakenKeys) -> bool:
        key = taken.key_of(self.out[i][1])
        return key is not None and taken.is_taken(key)

    def _key_given(self, lines: list[int], taken: TakenKeys) -> list[int]:
        """Parmi ces lignes, celles dont la clé reste la même quand on les rejoue avec
        d'autres numéros (rien n'est tiré) : leur clé vient de la ligne, pas du compteur."""
        if not lines:
            return []
        probes = [
            (
                self.documents[i],
                {n: [v + _PROBE_OFFSET for v in vs] for n, vs in self.draws[i].items()},
            )
            for i in lines
        ]
        outcomes = self._run(probes)
        return [
            i
            for i, outcome in zip(lines, outcomes, strict=True)
            if outcome[0] == "ok" and taken.key_of(outcome[1]) == taken.key_of(self.out[i][1])
        ]

    def _shift(self, j: int) -> None:
        """La ligne `j` abandonne ses numéros ; elle et les lignes suivantes qui en ont tiré
        prennent, dans l'ordre, les numéros qui suivent, puis sont rejouées."""
        tail = [i for i in range(j, len(self.documents)) if self._drew(i)]
        names = {n for i in tail for n in self.draws[i]}
        for name in sorted(names):
            stream = [v for i in tail[1:] for v in self.draws[i].get(name, [])]
            dropped = len(self.draws[j].get(name, []))
            if self.counters is not None:
                stream += [self.counters.draw(name) for _ in range(dropped)]
            pos = 0
            for i in tail:
                count = len(self.draws[i].get(name, []))
                if count:
                    self.draws[i][name] = stream[pos : pos + count]
                    pos += count
        for i in tail:
            del self.out[i]
        self.rounds(tail)
