"""Le coût d'un XPath de `patch_document`, estimé avant de l'évaluer (ticket 87a9b736).

lxml évalue XPath en C, sans limite et sans pouvoir être interrompu depuis Python : un
chemin qui relit le document dans des prédicats imbriqués, qui suit un axe large depuis
des milliers de nœuds ou qui fait trier un grand ensemble occupe un fil du serveur pendant
des minutes. Un délai posé autour du fil n'arrête rien : le calcul continue. La borne est
donc posée **avant** l'évaluation, en deux temps.

1. `parse` lit le chemin avec la grammaire de XPath 1.0, sans les tolérances de lxml : ce
   qui n'est pas lu ici n'est pas évalué. Seules les fonctions du standard sont admises ;
   une fonction préfixée (les extensions qu'un préfixe déclaré par le document active dans
   lxml) est refusée.
2. `estimate` majore le travail de l'évaluation, pour un document mesuré par
   `DocumentStats` : les nœuds parcourus par chaque pas, les prédicats évalués pour chaque
   nœud retenu, les ensembles fusionnés sans doublon, comparés ou triés, les textes lus.
   Le compte se fait sur toutes les évaluations d'une sous-expression à la fois : les
   enfants de six cents tâches sont au plus les nœuds du document, pas six cents fois
   l'élément le plus large. Le nombre d'éléments de chaque nom borne ce qu'un test de nom
   retient.

À la racine du chemin, quand la suite coûterait plus cher que le début, le début est
évalué pour compter les nœuds qu'il désigne (`count`) : `//a[@id='x']/following-sibling::*`
part d'un nœud, pas de tous les `a`. Ce compte est lui-même dans le coût.

L'unité est un nœud parcouru. Mesuré sur des documents de synthèse (prédicats imbriqués,
axes larges, jointures, tris, textes longs ; documents larges ou profonds) : une unité
prend de quelques nanosecondes à une vingtaine, et l'estimation majore le calcul
réel, souvent de beaucoup, parce qu'elle ignore ce que les prédicats écartent. C'est un
modèle de l'évaluateur, pas une preuve : il borne le coût, il ne remplace pas un délai.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from lxml import etree

# Niveaux d'imbrication (parenthèses, prédicats, arguments) et opérateurs lus : la lecture
# et l'estimation sont récursives.
MAX_NESTING = 16
MAX_OPERATORS = 64
# Comparaisons d'une fusion sans doublon comptées pour une unité.
_MERGE = 8.0
# Caractères lus ou recopiés pour une unité ; caractères examinés un à un pour une unité.
_CHARS = 64.0
_SCAN = 16.0
# Pas d'une comparaison d'ordre entre deux nœuds comptés pour une unité.
_SORT = 4.0
# Unités pour rendre un nœud à Python.
_PROXY = 16.0
# Longueur d'un nombre ou d'un booléen rendu en chaîne.
_SHORT = 32.0
# Au-delà, le compte s'arrête : le chemin est refusé quel que soit le budget.
_CEILING = 1e18


class XPathRefused(Exception):
    """Un chemin qui n'est pas lu, ou qui appelle une fonction hors du standard."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# --- Lecture (XPath 1.0) ------------------------------------------------------------------


@dataclass(frozen=True)
class Scalar:
    """Un nombre, une chaîne (sa longueur) ou une variable."""

    length: float
    number: bool = False


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple[Expr, ...]


@dataclass(frozen=True)
class Binary:
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True)
class Negate:
    operand: Expr


@dataclass(frozen=True)
class Group:
    """Une expression entre parenthèses : lxml trie l'ensemble qu'elle rend."""

    inner: Expr


@dataclass(frozen=True)
class Step:
    axis: str
    test: str  # « name », « any » (`*`, `p:*`), « node », « text » (texte, commentaire…)
    name: str | None
    predicates: tuple[Expr, ...]
    end: int  # où le pas finit dans le chemin ; 0 pour le pas que « // » sous-entend


@dataclass(frozen=True)
class Path:
    """Un chemin de localisation, ou une expression filtrée suivie de pas."""

    base: Expr | None
    absolute: bool
    predicates: tuple[Expr, ...]  # ceux de l'expression filtrée
    steps: tuple[Step, ...]
    start: int  # où l'expression commence dans le chemin
    filter_end: int  # où l'expression filtrée y finit


Expr = Scalar | Call | Binary | Negate | Group | Path

AXES = frozenset(
    {
        "ancestor",
        "ancestor-or-self",
        "attribute",
        "child",
        "descendant",
        "descendant-or-self",
        "following",
        "following-sibling",
        "namespace",
        "parent",
        "preceding",
        "preceding-sibling",
        "self",
    }
)
_NODE_TYPES = {"node": "node", "text": "text", "comment": "text", "processing-instruction": "text"}
# La bibliothèque de fonctions de XPath 1.0, en entier. Aucune autre n'est admise.
CORE_FUNCTIONS = frozenset(
    {
        "last", "position", "count", "id", "local-name", "namespace-uri", "name",
        "string", "concat", "starts-with", "contains", "substring-before", "substring-after",
        "substring", "string-length", "normalize-space", "translate",
        "boolean", "not", "true", "false", "lang",
        "number", "sum", "floor", "ceiling", "round",
    }
)  # fmt: skip
_OPERATOR_NAMES = frozenset({"and", "or", "mod", "div"})
_OPERATORS = frozenset({"/", "//", "|", "+", "-", "=", "!=", "<", "<=", ">", ">="})
_STEP_STARTS = ("name", "axis", "type", "@", ".", "..")
_NAME = r"[^\W\d][\w.\-]*"
_TOKEN = re.compile(
    r"(?P<number>[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
    r"|(?P<string>\"[^\"]*\"|'[^']*')"
    rf"|(?P<variable>\${_NAME}(?::{_NAME})?)"
    rf"|(?P<name>{_NAME}(?::(?:{_NAME}|\*))?)"
    r"|(?P<symbol>//|::|\.\.|!=|<=|>=|[()\[\]@,/|+\-=<>*.])"
)
_SPACE = re.compile(r"[ \t\r\n]*")


@dataclass(frozen=True)
class _Token:
    kind: str  # number, string, variable, name, axis, type, function, operator, ou le symbole
    text: str
    start: int
    end: int


_END = _Token("end", "", -1, -1)


def _unread(path: str, start: int) -> XPathRefused:
    rest = path[start : start + 40]
    return XPathRefused(f"XPath non lu à partir de « {rest} »." if rest else "XPath incomplet.")


def _tokens(path: str) -> list[_Token]:
    """Les lexèmes, avec les règles de XPath 1.0 (§ 3.7) : `*` et `and`, `or`, `div`, `mod`
    sont des opérateurs après un opérande, des noms sinon ; un nom suivi de `(` est une
    fonction ou un type de nœud, suivi de `::` un axe."""
    tokens: list[_Token] = []
    pos = _SPACE.match(path).end()  # type: ignore[union-attr]
    while pos < len(path):
        found = _TOKEN.match(path, pos)
        if found is None:
            raise _unread(path, pos)
        kind, text = str(found.lastgroup), found.group()
        after = _SPACE.match(path, found.end()).end()  # type: ignore[union-attr]
        last = tokens[-1] if tokens else None
        operand = last is not None and last.kind not in ("@", "::", "(", "[", ",", "operator")
        if kind == "symbol":
            if text == "*":
                kind = "operator" if operand else "name"
            else:
                kind = "operator" if text in _OPERATORS else text
        elif kind == "name":
            if operand:
                if text not in _OPERATOR_NAMES:
                    raise _unread(path, pos)
                kind = "operator"
            elif path.startswith("::", after):
                if text not in AXES:
                    raise _unread(path, pos)
                kind = "axis"
            elif path.startswith("(", after):
                kind = "type" if text in _NODE_TYPES else "function"
        tokens.append(_Token(kind, text, pos, found.end()))
        pos = after
    return tokens


class _Parser:
    # Du moins liant au plus liant ; tous associatifs à gauche.
    _LEVELS: tuple[tuple[str, ...], ...] = (
        ("or",),
        ("and",),
        ("=", "!="),
        ("<", "<=", ">", ">="),
        ("+", "-"),
        ("*", "div", "mod"),
    )

    def __init__(self, path: str) -> None:
        self.path = path
        self.tokens = _tokens(path)
        self.pos = 0
        self.end = 0  # fin du dernier lexème lu
        self.nesting = 0
        self.operators = 0

    def peek(self) -> _Token:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else _END

    def error(self) -> XPathRefused:
        token = self.peek()
        return _unread(self.path, len(self.path) if token is _END else token.start)

    def take(self, kind: str, *texts: str) -> _Token | None:
        token = self.peek()
        if token.kind != kind or (texts and token.text not in texts):
            return None
        self.pos += 1
        self.end = token.end
        return token

    def expect(self, kind: str) -> _Token:
        token = self.take(kind)
        if token is None:
            raise self.error()
        return token

    def operator(self, *texts: str) -> _Token | None:
        token = self.take("operator", *texts)
        if token is not None:
            self.operators += 1
            if self.operators > MAX_OPERATORS:
                raise XPathRefused(f"XPath trop long : plus de {MAX_OPERATORS} opérateurs.")
        return token

    def whole(self) -> Expr:
        expr = self.expr()
        if self.peek() is not _END:
            raise self.error()
        return expr

    def expr(self) -> Expr:
        self.nesting += 1
        if self.nesting > MAX_NESTING:
            raise XPathRefused(f"XPath trop imbriqué : plus de {MAX_NESTING} niveaux.")
        expr = self.binary(0)
        self.nesting -= 1
        return expr

    def binary(self, level: int) -> Expr:
        if level == len(self._LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        while (found := self.operator(*self._LEVELS[level])) is not None:
            left = Binary(found.text, left, self.binary(level + 1))
        return left

    def unary(self) -> Expr:
        signs = 0
        while self.operator("-") is not None:
            signs += 1
        expr = self.path_expr()
        while self.operator("|") is not None:
            expr = Binary("|", expr, self.path_expr())
        return Negate(expr) if signs else expr

    def path_expr(self) -> Expr:
        token = self.peek()
        start = token.start
        if token.kind in ("number", "string", "variable", "function", "("):
            base = self.primary()
            predicates = self.predicates()
            filter_end = self.end
            steps: list[Step] = []
            if (slash := self.take("operator", "/", "//")) is not None:
                steps = self.relative(descendants=slash.text == "//")
            if not predicates and not steps:
                return base
            return Path(base, False, predicates, tuple(steps), start, filter_end)
        if (slash := self.take("operator", "/", "//")) is not None:
            if slash.text == "/" and self.peek().kind not in _STEP_STARTS:
                return Path(None, True, (), (), start, 0)  # « / » seul : la racine
            steps = self.relative(descendants=slash.text == "//")
            return Path(None, True, (), tuple(steps), start, 0)
        return Path(None, False, (), tuple(self.relative(descendants=False)), start, 0)

    def relative(self, *, descendants: bool) -> list[Step]:
        implied = Step("descendant-or-self", "node", None, (), 0)
        steps = [implied] if descendants else []
        steps.append(self.step())
        while (slash := self.take("operator", "/", "//")) is not None:
            if slash.text == "//":
                steps.append(implied)
            steps.append(self.step())
        return steps

    def step(self) -> Step:
        if self.take(".") is not None:
            return Step("self", "node", None, (), self.end)
        if self.take("..") is not None:
            return Step("parent", "node", None, (), self.end)
        axis = "child"
        if self.take("@") is not None:
            axis = "attribute"
        elif (named := self.take("axis")) is not None:
            axis = named.text
            self.expect("::")
        if (kind := self.take("type")) is not None:
            self.expect("(")
            if kind.text == "processing-instruction":
                self.take("string")
            self.expect(")")
            return Step(axis, _NODE_TYPES[kind.text], None, self.predicates(), self.end)
        name = self.expect("name").text
        if name == "*" or name.endswith(":*"):
            return Step(axis, "any", None, self.predicates(), self.end)
        return Step(axis, "name", name, self.predicates(), self.end)

    def predicates(self) -> tuple[Expr, ...]:
        found: list[Expr] = []
        while self.take("[") is not None:
            found.append(self.expr())
            self.expect("]")
        return tuple(found)

    def primary(self) -> Expr:
        token = self.peek()
        self.pos += 1
        self.end = token.end
        if token.kind == "number":
            return Scalar(_SHORT, number=True)
        if token.kind == "string":
            return Scalar(len(token.text) - 2)
        if token.kind == "variable":
            return Scalar(0)  # aucune variable n'est définie : lxml refuse à l'évaluation
        if token.kind == "(":
            expr = self.expr()
            self.expect(")")
            return Group(expr)
        if token.text not in CORE_FUNCTIONS:
            raise XPathRefused(
                f"« {token.text}() » n'est pas une fonction de XPath 1.0 : aucune fonction "
                "d'extension n'est admise, même pour un préfixe que le document déclare."
            )
        self.expect("(")
        args: list[Expr] = []
        if self.take(")") is None:
            args.append(self.expr())
            while self.take(",") is not None:
                args.append(self.expr())
            self.expect(")")
        return Call(token.text, tuple(args))


def parse(path: str) -> Expr:
    """L'expression lue ; `XPathRefused` si elle n'est pas du XPath 1.0 strict, si elle
    appelle une fonction hors du standard, ou si elle est trop imbriquée."""
    return _Parser(path).whole()


def _evaluated(steps: tuple[Step, ...]) -> list[Step]:
    """Les pas comme lxml les évalue : « // » suivi d'un pas `child` ou `descendant` sans
    prédicat est un seul pas `descendant`, qui rend ses nœuds dans l'ordre du document."""
    out: list[Step] = []
    for step in steps:
        last = out[-1] if out else None
        if (
            last is not None
            and (last.axis, last.test, last.predicates) == ("descendant-or-self", "node", ())
            and step.axis in ("child", "descendant")
            and not step.predicates
        ):
            out[-1] = replace(step, axis="descendant")
        else:
            out.append(step)
    return out


def _rank(expr: Expr) -> bool:
    return (isinstance(expr, Scalar) and expr.number) or expr == Call("last", ())


def _positional(predicate: Expr) -> bool:
    """Un rang (`[1]`, `[last()]`, `[position() = 2]`) : au plus un nœud par nœud de départ."""
    if isinstance(predicate, Binary) and predicate.op == "=":
        sides = (predicate.left, predicate.right)
        return Call("position", ()) in sides and any(_rank(side) for side in sides)
    return _rank(predicate)


# --- Mesures du document ------------------------------------------------------------------

# Ce que l'analyseur laisse les entités d'un document développer, au plus : un forfait, ou
# un facteur de la taille lue ; et le coût fixe qu'il compte pour chaque référence.
_ENTITY_ALLOWANCE = 1_000_000
_ENTITY_FACTOR = 5
_ENTITY_COST = 20


@dataclass
class DocumentStats:
    """Ce qui borne le travail d'un XPath sur un document. Tout est un majorant : une
    opération qui retire des nœuds ne les décompte pas."""

    nodes: int = 1  # éléments, textes, commentaires, instructions ; plus la racine du document
    attributes: int = 0
    depth: int = 1  # niveaux d'éléments
    children: int = 1  # nœuds enfants d'un même élément, au plus
    element_attributes: int = 1  # attributs d'un même élément, au plus
    value: int = 0  # la plus longue valeur d'attribut
    name: int = 1  # le plus long nom d'élément, d'attribut ou d'instruction
    namespaces: int = 1  # espaces de noms déclarés, avec celui de `xml`
    size: int = 0  # caractères du document : majore tous ses textes réunis
    all_elements: int = 0
    elements: Counter[str] = field(default_factory=Counter)  # par nom, espace de noms compris
    attribute_names: Counter[str] = field(default_factory=Counter)
    unnamed_attributes: int = 0  # attributs écrits depuis, dont le nom n'est pas suivi

    def add(self, element: Any, source: str) -> None:
        """Compte un élément et ce qu'il contient ; `source` est le XML dont il vient."""
        level = deepest = 0
        for event, node in etree.iterwalk(element, events=("start", "end", "comment", "pi")):
            if event == "end":
                level -= 1
                continue
            self.nodes += 1 if node.tail is None else 2
            if event != "start":
                if event == "pi":
                    self.name = max(self.name, len(node.target or ""))
                continue
            level += 1
            deepest = max(deepest, level)
            if not isinstance(node.tag, str):
                continue  # une référence d'entité gardée telle quelle
            self.all_elements += 1
            self.elements[node.tag] += 1
            self.name = max(self.name, len(node.tag))
            if node.text is not None:
                self.nodes += 1
            # Entre deux enfants, au plus un texte.
            self.children = max(self.children, 2 * len(node) + 1)
            attributes = node.attrib
            if attributes:
                self.attributes += len(attributes)
                self.element_attributes = max(self.element_attributes, len(attributes))
                for name, value in attributes.items():
                    self.attribute_names[name] += 1
                    self.name = max(self.name, len(name))
                    self.value = max(self.value, len(value))
        self.depth = max(self.depth, deepest)
        self.namespaces += source.count("xmlns")
        self.size += len(source)
        if "<!ENTITY" in source:
            # La valeur de chaîne d'un nœud développe les entités que le document déclare.
            grown = max(_ENTITY_ALLOWANCE, _ENTITY_FACTOR * len(source))
            self.size += grown
            self.nodes += grown // _ENTITY_COST

    def grow(self, fragment: Any, source: str) -> None:
        """Un élément ajouté au document, ou qui en remplace un : sa place n'est pas connue,
        la profondeur s'ajoute et la largeur gagne un nœud."""
        added = DocumentStats()
        added.add(fragment, source)
        self.nodes += added.nodes
        self.attributes += added.attributes
        self.depth += added.depth
        self.children = max(self.children + 2, added.children)
        self.element_attributes = max(self.element_attributes, added.element_attributes)
        self.value = max(self.value, added.value)
        self.name = max(self.name, added.name)
        self.namespaces += added.namespaces
        self.size += added.size
        self.all_elements += added.all_elements
        self.elements.update(added.elements)
        self.attribute_names.update(added.attribute_names)

    def wrote(self, length: int) -> None:
        """Un attribut ou un texte de `length` caractères a pu être ajouté ou remplacé."""
        self.nodes += 1
        self.children += 1
        self.attributes += 1
        self.element_attributes += 1
        self.unnamed_attributes += 1
        self.value = max(self.value, length)
        self.size += length


def measure(root: Any, source: str) -> DocumentStats:
    """Les mesures du document de racine `root`, lu depuis `source`."""
    stats = DocumentStats()
    stats.add(root, source)
    outside = len([*root.itersiblings(preceding=True), *root.itersiblings()])
    stats.nodes += outside  # commentaires et instructions hors de l'élément racine
    stats.children = max(stats.children, outside + 1)
    return stats


# --- Estimation ---------------------------------------------------------------------------


class _Unbounded(Exception):
    """Le compte a dépassé `_CEILING`."""


@dataclass(frozen=True)
class _Family:
    """Les nœuds depuis lesquels une expression est évaluée, une fois chacun."""

    count: float  # évaluations
    kind: str  # « element » (ou texte, commentaire…), « attribute », « namespace », « text »
    repeats: float  # fois où un même nœud y revient, au plus


@dataclass(frozen=True)
class _Value:
    """Ce que rend une expression, sur toutes ses évaluations."""

    cost: float
    kind: str  # « scalar » pour une valeur ; sinon le genre des nœuds rendus
    each: float  # nœuds rendus par une évaluation, au plus
    total: float  # nœuds rendus par toutes
    repeats: float  # évaluations qui rendent un même nœud, au plus
    apart: bool  # dans une évaluation, aucun nœud rendu n'en contient un autre
    ordered: bool  # chaque évaluation rend ses nœuds dans l'ordre du document
    length: float = 0.0  # valeur : ses caractères dans une évaluation, au plus
    lengths: float = 0.0  # valeur : ses caractères dans toutes


def _narrowed(value: _Value, each: float, total: float) -> _Value:
    alone = each <= 1
    return replace(
        value,
        each=each,
        total=total,
        apart=value.apart or alone,
        ordered=value.ordered or alone,
    )


class _Estimator:
    def __init__(
        self,
        path: str,
        stats: DocumentStats,
        namespaces: Mapping[str, str],
        count: Callable[[str], float] | None,
        afford: float,
    ) -> None:
        self.path_text = path
        self.stats = stats
        self.namespaces = namespaces
        self.count = count
        self.afford = afford
        self.levels = float(stats.depth + 1)

    def top(self, expr: Expr) -> float:
        return self.result(self.value(expr, _Family(1.0, "element", 1.0), refine=True)).cost

    def result(self, value: _Value) -> _Value:
        """Le résultat du chemin : trié, puis un objet Python par nœud."""
        value = self.sorted(value)
        if value.kind == "scalar":
            return value
        return replace(value, cost=value.cost + _PROXY * value.total)

    # --- Valeurs ---

    def scalar(
        self, cost: float, count: float, length: float = _SHORT, lengths: float | None = None
    ) -> _Value:
        if not cost <= _CEILING:
            raise _Unbounded
        total = count * length if lengths is None else lengths
        return _Value(cost, "scalar", 1.0, count, count, True, True, length, total)

    def context(self, family: _Family) -> _Value:
        """Le nœud courant de chaque évaluation."""
        return _Value(0.0, family.kind, 1.0, family.count, family.repeats, True, True)

    def sorted(self, value: _Value) -> _Value:
        """lxml trie cet ensemble : chaque comparaison remonte aux ancêtres des deux nœuds ;
        hors de l'ordre du document, elle parcourt aussi leurs frères."""
        if value.kind == "scalar" or value.each <= 1:
            return value
        steps = self.levels
        if not value.ordered:
            steps = math.log2(value.each + 1) * (self.stats.children + self.levels)
        return replace(value, cost=value.cost + value.total * steps / _SORT, ordered=True)

    def read(self, value: _Value, count: float) -> tuple[float, float]:
        """(caractères, nœuds parcourus) pour lire la valeur de chaîne de tous ses nœuds."""
        stats = self.stats
        if value.kind == "scalar":
            return value.lengths, 0.0
        if value.kind == "attribute":
            return value.total * stats.value, value.total
        if value.kind == "namespace":
            return value.total * stats.size, value.total
        if value.kind == "text":
            return min(value.total, value.repeats) * stats.size, value.total
        # Un élément vaut tout le texte qu'il contient ; un texte est sous `levels` éléments.
        nesting = 1.0 if value.apart else self.levels
        documents = min(value.total, self.levels * value.repeats, count * nesting)
        return documents * stats.size, documents * stats.nodes

    def first(self, value: _Value, count: float) -> tuple[float, float, float]:
        """La valeur de chaîne du premier nœud de chaque évaluation : (caractères d'une
        évaluation au plus, caractères de toutes, nœuds parcourus)."""
        stats = self.stats
        if value.kind == "scalar":
            return value.length, value.lengths, 0.0
        chars, visits = self.read(value, count)
        if value.kind == "attribute":
            return float(stats.value), min(count * stats.value, chars), min(count, visits)
        if value.kind in ("namespace", "text"):
            return float(stats.size), min(count * stats.size, chars), min(count, visits)
        return float(stats.size), min(count * stats.size, chars), min(count * stats.nodes, visits)

    def reading(self, value: _Value, count: float) -> float:
        _, lengths, visits = self.first(value, count)
        return lengths / _CHARS + visits

    # --- Expressions ---

    def value(self, expr: Expr, family: _Family, *, refine: bool = False) -> _Value:
        """Ce que rend `expr`, évaluée une fois depuis chaque nœud de `family`. `refine` :
        elle n'est évaluée qu'une fois, depuis la racine ; ses débuts peuvent être comptés."""
        count = family.count
        if isinstance(expr, Scalar):
            return self.scalar(count, count, expr.length)
        if isinstance(expr, Group):
            return self.sorted(self.value(expr.inner, family, refine=refine))
        if isinstance(expr, Negate):
            operand = self.sorted(self.value(expr.operand, family))
            return self.scalar(operand.cost + count + self.reading(operand, count), count)
        if isinstance(expr, Binary):
            return self.binary(expr, family, refine=refine and expr.op == "|")
        if isinstance(expr, Call):
            return self.call(expr, family)
        return self.path(expr, family, refine=refine)

    def binary(self, expr: Binary, family: _Family, *, refine: bool = False) -> _Value:
        count = family.count
        left = self.value(expr.left, family, refine=refine)
        right = self.value(expr.right, family, refine=refine)
        if expr.op in ("or", "and"):
            return self.scalar(left.cost + right.cost + count, count)
        if expr.op in ("+", "-", "*", "div", "mod"):
            left, right = self.sorted(left), self.sorted(right)
            read = self.reading(left, count) + self.reading(right, count)
            return self.scalar(left.cost + right.cost + count + read, count)
        cost = left.cost + right.cost + count
        # Chaque nœud d'un côté rencontre chaque nœud de l'autre, dans une même évaluation.
        pairs = min(left.total * right.each, left.each * right.total)
        if expr.op == "|":
            cost += pairs / _MERGE
            if not cost <= _CEILING:
                raise _Unbounded
            stats = self.stats
            return _Value(
                cost,
                left.kind if left.kind == right.kind != "scalar" else "element",
                min(left.each + right.each, float(stats.nodes + stats.attributes)),
                left.total + right.total,
                min(count, left.repeats + right.repeats),
                False,
                False,
            )
        # Comparaison : les valeurs de chaîne sont lues, puis comparées caractère à caractère
        # quand elles commencent de même.
        left_chars, left_visits = self.read(left, count)
        right_chars, right_visits = self.read(right, count)
        compared = min(left.each * right_chars, right.each * left_chars)
        cost += pairs + (left_chars + right_chars + compared) / _CHARS + left_visits + right_visits
        return self.scalar(cost, count)

    def call(self, expr: Call, family: _Family) -> _Value:
        count, stats, name = family.count, self.stats, expr.name
        args = [self.value(arg, family) for arg in expr.args]
        if name != "count":
            args = [self.sorted(arg) for arg in args]  # lxml trie l'argument
        cost = count + sum(arg.cost for arg in args)
        if name in ("last", "position", "true", "false", "count", "boolean", "not"):
            return self.scalar(cost, count)
        if name in ("name", "local-name", "namespace-uri"):
            return self.scalar(cost, count, float(stats.name))
        # Sans argument, la fonction lit le nœud courant.
        subject = args[0] if args else self.context(family)
        if name in ("sum", "id"):
            chars, visits = self.read(subject, count)
            cost += chars / _CHARS + visits + subject.total
            if name == "sum":
                return self.scalar(cost, count)
            # Chaque mot est cherché, puis ajouté sans doublon, dans l'ordre des mots.
            words = chars / 2 + subject.total
            found = min(words, float(stats.nodes))
            cost += words * found / _MERGE
            if not cost <= _CEILING:
                raise _Unbounded
            return _Value(
                cost, "element", found, min(words, count * found), count, False, found <= 1
            )
        firsts = [self.first(arg, count) for arg in args] or [self.first(subject, count)]
        texts = sum(first[1] for first in firsts)
        cost += sum(first[2] for first in firsts)
        length, lengths, _ = firsts[0]
        if name in ("string", "number", "floor", "ceiling", "round", "lang"):
            cost += texts / _CHARS + (count * self.levels if name == "lang" else 0.0)
            return self.scalar(cost, count, length, lengths)
        if name == "concat":
            # La chaîne en construction est recopiée à chaque argument.
            cost += texts * len(firsts) / _CHARS
            return self.scalar(cost, count, sum(first[0] for first in firsts), texts)
        # Les autres fonctions examinent la chaîne caractère par caractère ; la recherche
        # d'une chaîne dans une autre essaie chaque position de la première.
        others = firsts[1:]
        crossed = min(
            lengths * sum(other[0] for other in others),
            length * sum(other[1] for other in others),
        )
        if name == "translate":
            return self.scalar(cost + texts + crossed / _MERGE, count, length, lengths)
        cost += (texts + crossed) / _SCAN
        if name in ("substring", "substring-before", "substring-after", "normalize-space"):
            return self.scalar(cost, count, length, lengths)
        return self.scalar(cost, count)  # contains, starts-with, string-length

    # --- Chemins ---

    def path(self, expr: Path, family: _Family, *, refine: bool = False) -> _Value:
        count = family.count
        cost, counted = count, 0.0
        steps = _evaluated(expr.steps)
        if expr.base is not None:
            found = self.value(expr.base, family, refine=refine)
            cost += found.cost
            if found.kind == "scalar":  # lxml refuse à l'évaluation
                found = _Value(0.0, "element", 1.0, count, count, True, True)
            current = found
            for predicate in expr.predicates:
                inner = _Family(current.total, current.kind, current.repeats)
                cost += self.sorted(self.value(predicate, inner)).cost + current.total
                if _positional(predicate):
                    current = _narrowed(current, min(current.each, 1.0), min(current.total, count))
            if refine and expr.predicates:
                start = self.path_text[expr.start : expr.filter_end]
                current, counted = self.refined(start, steps, current, cost, counted)
        elif expr.absolute:
            current = _Value(0.0, "element", 1.0, count, count, True, True)
        else:
            current = self.context(family)
        for index, step in enumerate(steps):
            spent, current = self.step(step, current, count)
            cost += spent
            if not cost <= _CEILING:
                raise _Unbounded
            if refine and step.end:
                start = self.path_text[expr.start : step.end]
                current, counted = self.refined(start, steps[index + 1 :], current, cost, counted)
        return replace(current, cost=cost + counted)

    def refined(
        self, start: str, rest: list[Step], current: _Value, cost: float, counted: float
    ) -> tuple[_Value, float]:
        """Quand la suite (les pas qui restent, puis le tri du résultat) coûterait plus que
        le début du chemin, le début est évalué pour compter ses nœuds. `counted` : le coût
        des comptes déjà faits."""
        if self.count is None or current.each <= 1:
            return current, counted
        try:
            after, tail = current, 0.0
            for step in rest:
                spent, after = self.step(step, after, 1.0)
                tail += spent
            tail += self.result(replace(after, cost=0.0)).cost
        except _Unbounded:
            tail = math.inf
        if tail <= cost or not counted + cost <= self.afford:
            return current, counted
        exact = max(0.0, float(self.count(start)))
        current = _narrowed(current, min(current.each, exact), min(current.total, exact))
        return current, counted + cost

    def step(self, step: Step, before: _Value, count: float) -> tuple[float, _Value]:
        """(coût, nœuds rendus) d'un pas, suivi depuis les nœuds de `before` dans chacune
        des `count` évaluations du chemin."""
        stats, levels = self.stats, self.levels
        nodes, wide = float(stats.nodes), float(stats.children)
        each, total, repeats = before.each, before.total, before.repeats
        single = each <= 1
        axis, kind = step.axis, "element"
        # `fan` : nœuds parcourus depuis un nœud, au plus ; `reach` : depuis tous ;
        # `sources` : nœuds de départ distincts qui mènent à un même nœud, au plus.
        # `merges` : les résultats de chaque nœud de départ sont fusionnés sans doublon.
        merges = True
        if axis == "child":
            fan, reach, sources, merges = wide, nodes * repeats, 1.0, False
            ordered, apart = single or (before.ordered and before.apart), single or before.apart
        elif axis == "attribute":
            fan, reach, sources = float(stats.element_attributes), stats.attributes * repeats, 1.0
            kind, merges, ordered, apart = "attribute", False, single or before.ordered, True
        elif axis == "self":
            fan, reach, sources, kind, merges = 1.0, total, 1.0, before.kind, False
            ordered, apart = before.ordered, before.apart
        elif axis == "namespace":
            fan, reach, sources = float(stats.namespaces), total * stats.namespaces, 1.0
            kind, ordered, apart = "namespace", single, True
        elif axis == "parent":
            fan, reach, sources = 1.0, total, wide + stats.element_attributes
            ordered, apart = single, single
        elif axis in ("descendant", "descendant-or-self"):
            fan, reach, sources = nodes, nodes * levels * repeats, levels
            ordered, apart = single or before.ordered, False
        elif axis in ("ancestor", "ancestor-or-self"):
            fan, reach, sources = levels, total * levels, nodes
            ordered, apart = False, False
        elif axis in ("following-sibling", "preceding-sibling"):
            fan, reach, sources = wide, nodes * wide * repeats, wide
            ordered, apart = single and axis == "following-sibling", single
        else:  # following, preceding
            fan, reach, sources = nodes, nodes * nodes * repeats, nodes
            ordered = axis == "following" and (single or (before.ordered and before.apart))
            apart = False
        walked = min(total * fan, reach) + total
        # Nœuds du document que le test peut retenir ; chacun l'est une fois par nœud de
        # départ qui y mène.
        matching = self.matching(step, kind, walked)
        kept = min(walked, matching * min(total, sources * repeats))
        kept_each = min(each * fan + each, matching * min(each, sources))
        if axis in ("self", "parent") or (axis == "attribute" and step.test == "name"):
            kept, kept_each = min(kept, total), min(kept_each, each)  # un par nœud de départ
        if step.test == "text":
            kind = "text"
        cost = walked + kept
        if step.predicates:
            candidates = _Family(kept, kind, min(kept, sources * repeats))
            for predicate in step.predicates:
                cost += self.value(predicate, candidates).cost + kept
            if any(_positional(predicate) for predicate in step.predicates):
                kept, kept_each = min(kept, total), min(kept_each, each)
        after_each = min(kept_each, matching)
        if merges and not single:
            cost += kept * after_each / _MERGE
        if not cost <= _CEILING:
            raise _Unbounded
        alone = after_each <= 1
        return cost, _Value(
            0.0,
            kind,
            after_each,
            min(kept, count * after_each),
            min(count, sources * repeats),
            apart or alone or kind != "element",
            ordered or alone,
        )

    def matching(self, step: Step, kind: str, walked: float) -> float:
        stats = self.stats
        if kind == "namespace":
            return walked
        if kind == "attribute":
            if step.test != "name":
                return float(stats.attributes)
            known = stats.attribute_names.get(self.qualified(step.name), 0)
            return float(known + stats.unnamed_attributes)
        if step.test == "name":
            return float(stats.elements.get(self.qualified(step.name), 0))
        return float(stats.all_elements if step.test == "any" else stats.nodes)

    def qualified(self, name: str | None) -> str:
        """Le nom comme lxml l'écrit (`{espace de noms}local`) ; un préfixe inconnu est
        refusé par lxml à l'évaluation."""
        prefix, colon, local = (name or "").rpartition(":")
        return f"{{{self.namespaces.get(prefix, '')}}}{local}" if colon else local


def estimate(
    path: str,
    stats: DocumentStats,
    namespaces: Mapping[str, str],
    *,
    count: Callable[[str], float] | None = None,
    afford: float = math.inf,
) -> float:
    """Le coût au pire de `path`, évalué depuis l'élément racine du document mesuré ;
    `math.inf` quand il sort de toute borne. `XPathRefused` si le chemin n'est pas lu.

    `count(début)` rend le nombre de nœuds que le début du chemin désigne ; il n'est appelé
    que si ce qu'il coûte tient dans `afford`."""
    expr = parse(path)
    try:
        return _Estimator(path, stats, namespaces, count, afford).top(expr)
    except _Unbounded:
        return math.inf
