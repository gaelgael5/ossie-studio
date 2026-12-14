"""Moteur JSLT des imports : analyse, profil d'écriture, évaluation bornée.

Repris de l'application Miles (`socle/python/src/miles_socle/transform/engine.py`, commit
`aa88631`, 4 novembre 2026), pour les imports des référentiels (ticket docflow
cda9c43a : « reprendre ce qu'on a fait pour Miles » — même moteur, même profil
d'écriture). Seuls les imports internes changent. Toute correction faite d'un côté
est à reporter de l'autre.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, time
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from urban_json import (
    FunctionRegistry,
    JsltError,
    JsltSemanticError,
    JsltSyntaxError,
    default_registry,
)
from urban_json.ast import JsltBase
from urban_json.ast.nodes import JsltFunctionCall, JsltPath
from urban_json.parsing import parse_to_tree
from urban_json.parsing.script_builder_visitor import ScriptBuilderVisitor
from urban_json.runtime import JsltEvaluationVisitor, RuntimeContext, Sources

from ossie_studio.imports.jslt_profile import Violation, unknown_functions

CAST_FUNCTION = "convert"
_CORE_MODULE = "urban_json.functions."
# Fonctions du cœur écartées malgré tout (Gael, 26/11/2026) : `today` rend la date du
# jour, donc un import rejoué un autre jour donnerait un autre résultat. `now` et `uuid`,
# présentes depuis urban-json 0.2.1, restent admises : personne ne s'en sert pour
# l'instant, et Gael a choisi de ne bloquer que `today`.
_EXCLUDED = frozenset({"today"})
_CAST_DESCRIPTION = (
    "Convertit une valeur selon un suffixe #type (integer, decimal, boolean, string,"
    " datetime, time, uuid, uri). Une valeur absente reste absente ; une valeur"
    " incompatible est une erreur nommant le chemin, jamais une valeur par défaut."
)


class TemplateSyntaxError(Exception):
    def __init__(self, message: str, line: int | None, column: int | None) -> None:
        super().__init__(message)
        self.message, self.line, self.column = message, line, column


class UnknownFunctionError(Exception):
    """Template lisible qui appelle des fonctions absentes du catalogue, situées."""

    def __init__(self, violations: tuple[Violation, ...]) -> None:
        super().__init__(f"{len(violations)} fonction(s) inconnue(s)")
        self.violations = violations


class UnsupportedConstructError(Exception):
    """Lisible par la grammaire du moteur, mais pas encore construite par lui.

    Le cas mesuré le 31/10/2026 : `nin`, `contains`, `size` et `empty` dans un filtre
    `[?(…)]`. La grammaire les ANNONCE — le message d'erreur du moteur les liste comme
    attendus — et le constructeur d'AST lève `NotImplementedError` dessus. Sans cette
    reprise, l'exception traversait Miles jusqu'à un 500 : une saisie de l'utilisateur
    ne doit jamais produire une erreur serveur, elle produit un refus qui la nomme.

    Distincte de `TemplateSyntaxError` : le texte n'a rien de fautif, c'est le moteur
    qui ne sait pas encore le faire. Le jour où il saura, le refus disparaîtra de
    lui-même sans qu'on touche à Miles.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class EvaluationError(Exception):
    def __init__(
        self,
        code: str,
        message: str | None = None,
        path: str | None = None,
        expected: str | None = None,
    ) -> None:
        super().__init__(code)
        self.code, self.message, self.path, self.expected = code, message, path, expected


class _CastError(Exception):
    def __init__(self, expected: str) -> None:
        super().__init__(expected)
        self.expected = expected


class _BudgetExceeded(Exception):
    pass


@dataclass(frozen=True)
class Template:
    source: str
    ast: JsltBase


@dataclass(frozen=True)
class Limits:
    """Bornes d'une évaluation ouverte à toute personne connectée (conditions d'affichage,
    ticket f285aac7), en plus du nombre de nœuds : celui-ci ne voit ni le temps ni la
    mémoire que prend UN nœud. Vérifiées après chaque nœud : une valeur qui double à
    chaque tour (`reduce(…, $.acc + $.acc, …)`) est arrêtée dès qu'elle dépasse
    `max_value`, et l'évaluation s'arrête passé `deadline`. Limite assumée : un appel de
    fonction déjà parti n'est pas interrompu (un fil Python ne s'interrompt pas) ; les
    fonctions coûteuses connues ont leurs propres garde-fous (`condition_guards`)."""

    # Instant (lu sur `clock`) après lequel l'évaluation s'arrête.
    deadline: float
    # Taille maximale d'une valeur intermédiaire : caractères d'un texte, éléments d'un
    # tableau ou d'un objet.
    max_value: int
    # Remplaçable dans les tests : pas d'attente réelle.
    clock: Callable[[], float] = monotonic

    def check(self, value: Any) -> None:
        if isinstance(value, (str, list, dict)) and len(value) > self.max_value:
            raise EvaluationError(
                "evaluation", f"valeur trop grande ({len(value)}, maximum {self.max_value})"
            )
        if self.clock() > self.deadline:
            raise EvaluationError("evaluation", "délai de calcul dépassé")


def parse_ast(source: str) -> JsltBase:
    """Arbre du moteur pour ce texte, sans vérifier le catalogue de fonctions."""
    try:
        ast: JsltBase = ScriptBuilderVisitor().visit(parse_to_tree(source))
    except JsltSyntaxError as exc:
        raise TemplateSyntaxError(str(exc), exc.line, exc.column) from None
    except JsltSemanticError as exc:
        location = exc.location
        raise TemplateSyntaxError(
            str(exc), getattr(location, "line", None), getattr(location, "column", None)
        ) from None
    except NotImplementedError as exc:
        # Attrapée ICI et nulle part ailleurs : le constructeur d'AST du moteur lève
        # `NotImplementedError` sur ce que sa grammaire accepte mais qu'il ne sait pas
        # encore bâtir. C'est une saisie de l'utilisateur, donc un REFUS — jamais une
        # erreur serveur. La portée est étroite exprès : la seule chose enveloppée est
        # l'analyse d'un texte que la personne vient de taper.
        raise UnsupportedConstructError(str(exc)) from None
    except RecursionError:
        # Des milliers de parenthèses imbriquées épuisent la pile de l'analyseur : c'est
        # une saisie, donc un refus nommé, jamais une erreur serveur (ticket f285aac7).
        raise TemplateSyntaxError("expression trop imbriquée", None, None) from None
    return ast


def compile_template(source: str, registry: FunctionRegistry | None = None) -> Template:
    """Compile le template et refuse les fonctions absentes du catalogue ; tout le
    reste du langage est admis (ticket 2d39db17, plus de profil restrictif).
    `registry` : un catalogue plus large que celui des imports (les imports d'un type de
    la cartographie admettent `sequence`, `object` et `type`, ticket b2dbad17)."""
    ast = parse_ast(source)
    violations = unknown_functions(ast, registry or function_registry())
    if violations:
        raise UnknownFunctionError(violations)
    return Template(source, ast)


def evaluate(
    template: Template,
    document: Any,
    budget: int,
    *,
    registry: FunctionRegistry | None = None,
    limits: Limits | None = None,
) -> Any:
    """Applique le template ; toute erreur est explicite, jamais un résultat partiel.
    `registry` et `limits` : les garde-fous des conditions d'affichage (ticket f285aac7) ;
    absents, le registre et la borne de toujours (imports, champs calculés)."""
    # Sans message, la source vaut {} (Gael, 22/10/2026 : chaîne de transformations).
    # Cela remplace le refus d'une entrée vide d'abord livré (68cae2ff, critère 8) : un
    # template de constantes ou d'appels de fonctions sur {} est légitime.
    if document is None:
        document = {}
    context = RuntimeContext(Sources(document), registry or function_registry())
    evaluator = _Evaluator(context, budget, limits)
    try:
        return template.ast.accept(evaluator)
    except _BudgetExceeded:
        raise EvaluationError("budget_depasse", expected=str(budget)) from None
    except EvaluationError:
        raise
    except (JsltError, ValueError, TypeError) as exc:
        raise EvaluationError("evaluation", str(exc)) from None
    except RecursionError:
        # Un arbre trop profond pour la pile : refus nommé, pas une erreur serveur.
        raise EvaluationError("evaluation", "expression trop imbriquée") from None


class _Evaluator(JsltEvaluationVisitor):
    """Évaluateur du moteur, borné en nombre de nœuds évalués.

    La sémantique n'est pas touchée : seules s'ajoutent la borne et la désignation du
    chemin fautif d'une conversion. Le langage n'a pas de boucle, mais `$source` itère
    sur les données : un document énorme ferait tourner un template sans fin visible.
    """

    def __init__(self, context: RuntimeContext, budget: int, limits: Limits | None = None) -> None:
        super().__init__(context)
        self._remaining = budget
        self._limits = limits
        for name in dir(JsltEvaluationVisitor):
            if name.startswith("visit_"):
                setattr(self, name, self._counted(getattr(self, name)))

    def _counted(self, visit: Callable[[Any], Any]) -> Callable[[Any], Any]:
        limits = self._limits

        def counted(node: Any) -> Any:
            self._remaining -= 1
            if self._remaining < 0:
                raise _BudgetExceeded
            result = visit(node)
            if limits is not None:
                limits.check(result)
            return result

        return counted

    def visit_function(self, node: JsltFunctionCall) -> Any:
        try:
            return super().visit_function(node)
        except _CastError as exc:
            target = node.arguments[0] if node.arguments else None
            path = target.value if isinstance(target, JsltPath) else None
            raise EvaluationError("conversion", path=path, expected=exc.expected) from None


def function_registry() -> FunctionRegistry:
    """Le registre unique de Miles : celui qu'évalue le moteur et que décrit le catalogue."""
    return _REGISTRY


Wrapper = Callable[[Callable[..., Any]], Callable[..., Any]]


def derived_registry(wrappers: Mapping[str, Wrapper]) -> FunctionRegistry:
    """Une copie du registre où les fonctions nommées sont enveloppées (garde-fous des
    conditions d'affichage, ticket f285aac7) ; les mêmes noms, la même description : ce
    que le registre unique compile s'évalue ici. Un nom absent du registre est une faute
    (une montée de version d'urban-json aurait retiré la fonction gardée)."""
    missing = sorted(set(wrappers) - {name.lower() for name in _REGISTRY.names()})
    if missing:
        raise LookupError(f"fonctions à garder absentes du registre : {missing}")
    registry = FunctionRegistry()
    for name in _REGISTRY.names():
        info = _REGISTRY.describe(name)
        if info is None:
            continue
        wrap = wrappers.get(name.lower())
        registry.register(
            name,
            wrap(info.function) if wrap is not None else info.function,
            info.path_args,
            info.description,
            lazy_args=info.lazy_args,
            description_en=info.description_en,
            doc=info.doc,
        )
    return registry


def _registry() -> FunctionRegistry:
    """Registre de Miles : les fonctions cœur du moteur, et sa conversion stricte.

    Isolé, jamais le registre par défaut du moteur lui-même, que `load_plugins` peut
    avoir garni de tout plugin installé (HTTP, SQL…). Seules entrent les fonctions
    définies dans le paquet `urban_json.functions` (Gael, 22/10/2026) : un plugin
    installé plus tard ne s'y glisse pas. Le catalogue dérive de ce registre.

    **Aucune liste blanche tenue à la main, et c'est une décision** (Gael, 03/11/2026) :
    tout le cœur passe, et « c'est la responsabilité de celui qui met les paquets à jour
    de vérifier que rien ne manque ». Tenir soixante-neuf noms aurait retardé chaque
    fonction utile qu'une version apporte, pour une protection que le filtre de module
    donne déjà — la frontière à défendre est cœur / plugin, pas fonction par fonction.
    La contrepartie revient à qui monte la version : relire ce qui ENTRE dans le profil
    et ce qui en SORT, puis l'annoncer. Mesuré au passage 0.1.0 → 0.2.1 : 56 → 69 ;
    0.2.1 → 0.8.0 : 69 → 205, aucune sortie ; `today` écartée ensuite (`_EXCLUDED`).
    """
    registry = FunctionRegistry()
    for name in default_registry.names():
        info = default_registry.describe(name)
        if info is None:
            continue
        # Le GENRE avant tout appel à `get` : depuis urban-json 0.2.1, les « fonctions de
        # sortie » (`to_block`, déclarées dans `$directives.output.mode`) font LEVER `get`
        # au lieu de rendre nul. Elles ne sont pas reprises — Miles n'admet pas
        # `$directives`, et les admettre élargirait ce que le moteur accepte.
        if info.kind != "function":
            continue
        # `info.function` ET NON `get(name)` : depuis urban-json 0.2.1, `get` rend une
        # enveloppe de contrôle d'arité dont le `__module__` est celui du registre. Le
        # filtre ci-dessous ne rejetait donc plus rien, et une fonction de plugin — HTTP,
        # SQL — entrait dans le profil d'écriture de Miles. Garde du 22/10/2026 tombée en
        # silence à la faveur d'une montée de version ; détail dans LESSONS.md.
        if not info.function.__module__.startswith(_CORE_MODULE):
            continue
        if name.lower() in _EXCLUDED:
            continue
        # Toute la description, pas seulement nom et chemins : depuis urban-json 0.8.0,
        # `ifelse`, `map`, `filter`, `reduce`… reçoivent des arguments NON évalués
        # (`lazy_args`). Les recopier sans eux faisait échouer ces fonctions dans le
        # moteur de Miles (« 'str' object is not callable »), alors qu'elles marchaient
        # dans celui d'urban-json. Garde ajoutée au passage 0.2.1 → 0.8.0.
        registry.register(
            name,
            info.function,
            info.path_args,
            info.description,
            lazy_args=info.lazy_args,
            description_en=info.description_en,
            doc=info.doc,
        )
    # Écart voulu au convert du moteur (voir _strict_convert) : il le remplace.
    registry.register(CAST_FUNCTION, _strict_convert, (), _CAST_DESCRIPTION)
    return registry


def _strict_convert(ctx: Any, value: Any = None, target: str = "string") -> Any:
    """Conversion sans valeur de secours : incompatible, c'est une erreur (critère 7).

    Écart voulu au `convert` du moteur, qui rend 0, "" ou faux pour une valeur absente
    et sérialise un objet en chaîne : un mapping faux passerait alors sans erreur.
    """
    if value is None:
        # Absent reste absent : c'est à `??` de fournir une valeur, explicitement.
        return None
    if isinstance(value, (dict, list)):
        raise _CastError(target)
    converter = _CONVERTERS.get(target)
    if converter is None:
        raise _CastError(target)
    try:
        return converter(value)
    except (ValueError, TypeError):
        raise _CastError(target) from None


def _integer(value: Any) -> int:
    if isinstance(value, bool):
        raise TypeError
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError
        return int(value)
    return int(value) if isinstance(value, int) else int(str(value).strip())


def _decimal(value: Any) -> float:
    if isinstance(value, bool):
        raise TypeError
    return float(value) if isinstance(value, (int, float)) else float(str(value).strip())


def _boolean(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower() if isinstance(value, str) else None
    if text in ("true", "false"):
        return text == "true"
    raise ValueError


def _string(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _uri(value: str) -> None:
    # Une URI porte au moins un schéma ; « commande/42 » n'en est pas une.
    if not urlsplit(value).scheme:
        raise ValueError


def _checked(parse: Callable[[str], Any]) -> Callable[[Any], str]:
    def convert(value: Any) -> str:
        if not isinstance(value, str):
            raise TypeError
        parse(value)
        return value

    return convert


_CONVERTERS: dict[str, Callable[[Any], Any]] = {
    "integer": _integer,
    "decimal": _decimal,
    "boolean": _boolean,
    "string": _string,
    "datetime": _checked(datetime.fromisoformat),
    "time": _checked(time.fromisoformat),
    "uuid": _checked(uuid.UUID),
    "uri": _checked(_uri),
}

# Construit une fois : les fonctions viennent du code installé, pas d'une configuration.
_REGISTRY = _registry()
