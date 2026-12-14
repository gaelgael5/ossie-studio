"""Points d'entrée Python (epic « Cartographie applicative dans raw », ticket
3343afe4) : fonctions pures sur les décorateurs lus par le parseur `python`.

- **FastAPI** : `@app.get(...)`, `@router.post(...)`… et `@router.api_route(...,
  methods=[...])` ; route = `prefix` de l'`APIRouter(...)` créé dans le fichier +
  chemin.
- **Flask** : `@app.route(..., methods=[...])` (GET par défaut), `@bp.get(...)` ;
  route = `url_prefix` du `Blueprint(...)` créé dans le fichier + chemin ; les
  paramètres `<int:id>` deviennent `{id}`.
- **Celery** : `@shared_task`, `@app.task`, `@celery.task` → tâche.

Un décorateur ne compte que sur un objet qui ressemble à une application ou à un
routeur (créé dans le fichier par `FastAPI()`, `APIRouter()`, `Flask()`,
`Blueprint()`, `Celery()`, ou nommé `app`, `router`, `api`, `bp`, `blueprint`,
`…_router`, `…_bp`). Une route non littérale garde son point d'entrée avec
`route: null`. Une route à plusieurs verbes donne un point d'entrée par verbe.

Les arguments sont lus en expressions (`Expr`), sans jamais exécuter le code : un
texte, un nombre, un nom, une liste, un dictionnaire, un appel. Un nom se lit par la
table des constantes de la source (`Constants`, ticket 4adb0ec3) ; introuvable, il
reste non résolu.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

HTTP_METHODS = {
    "get": "GET",
    "post": "POST",
    "put": "PUT",
    "patch": "PATCH",
    "delete": "DELETE",
    "head": "HEAD",
    "options": "OPTIONS",
}
# Fabriques d'application ou de routeur, et le mot-clé qui porte leur préfixe.
FACTORIES = {
    "FastAPI": "",
    "APIRouter": "prefix",
    "Flask": "",
    "Blueprint": "url_prefix",
    "Celery": "",
}
FASTAPI, FLASK = "fastapi", "flask"
_FRAMEWORKS = {"FastAPI": FASTAPI, "APIRouter": FASTAPI, "Flask": FLASK, "Blueprint": FLASK}
_ROUTER_NAME = re.compile(r"^(?:app|router|api|bp|blueprint|application)$|_router$|_bp$|_app$")
_CELERY_NAME = re.compile(r"^(?:app|celery|celery_app|worker)$|_celery$|_app$")
_FLASK_PARAM = re.compile(r"<(?:([\w]+)(?:\([^)>]*\))?:)?(\w+)>")


# --- Expressions lues ---------------------------------------------------------------------


@dataclass(frozen=True)
class Expr:
    """Une expression telle qu'écrite, lue sans l'exécuter.

    `kind` : `text` (chaîne littérale, `value`), `number` (`value`), `bool`, `none`,
    `ellipsis` (`...`), `name` (identifiant ou attribut pointé), `concat` (`a + b` ou
    chaînes juxtaposées, `items`), `list` (liste, tuple, ensemble : `items`), `dict`
    (`pairs`), `call` (`call`), `other`. `schema` : l'expression lue comme un type
    (`list[Commande]` d'un `response_model=`), quand elle peut en être un."""

    kind: str
    text: str
    value: str | int | bool | None = None
    items: tuple[Expr, ...] = ()
    pairs: tuple[tuple[Expr, Expr], ...] = ()
    call: Call | None = None
    schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class Call:
    """`objet.attribut(arguments)` tel qu'écrit : `target` est l'objet (vide pour
    `Depends(...)` ou `@shared_task`), `name` l'attribut ou le nom seul. Un
    décorateur sans parenthèses (`@login_required`) est un appel sans argument."""

    target: str
    name: str
    positional: tuple[Expr, ...] = ()
    named: dict[str, Expr] = field(default_factory=dict)
    text: str = ""


# Un décorateur est un appel (`@router.get("/x")`, `@login_required`).
Decorator = Call


def lit(value: str) -> Expr:
    """Une chaîne littérale (`"value"`)."""
    return Expr("text", repr(value), value=value)


def constant(text: str) -> Expr:
    """Un nom (`ROLE_ADMIN`, `Roles.ADMIN`)."""
    return Expr("name", text)


def call_of(expr: Expr | None) -> Call | None:
    return expr.call if expr is not None and expr.kind == "call" else None


def first_argument(call: Call, keyword: str) -> Expr | None:
    """Le premier argument positionnel, ou l'argument nommé `keyword`."""
    return call.positional[0] if call.positional else call.named.get(keyword)


# --- Constantes de la source --------------------------------------------------------------


class Constants:
    """Les constantes de module et de classe d'une source (`ADMIN = "admin"`,
    `class Roles: ADMIN = "admin"`), par nom qualifié (`app.roles.ADMIN`,
    `app.roles.Roles.ADMIN`), et les noms qualifiés des énumérations.

    Un nom écrit `X` dans le module `m` vise `m.X` s'il existe, sinon toute constante
    dont le nom qualifié finit par `.X` (`Roles.ADMIN` vise `app.roles.Roles.ADMIN`,
    `roles.ADMIN` vise `app.roles.ADMIN`) : lue si toutes les candidates ont la même
    valeur, non résolue sinon — on ne devine pas."""

    def __init__(
        self, values: Mapping[str, str | int] | None = None, enums: Iterable[str] = ()
    ) -> None:
        self.values = dict(values or {})
        self.enums = frozenset(enums)

    @staticmethod
    def _candidates(names: Iterable[str], text: str, module: str) -> list[str]:
        local = f"{module}.{text}" if module else text
        pool = list(names)
        if local in pool:
            return [local]
        return [q for q in pool if q == text or q.endswith("." + text)]

    def value(self, text: str, module: str = "") -> str | int | None:
        found = {self.values[q] for q in self._candidates(self.values, text, module)}
        return found.pop() if len(found) == 1 else None

    def is_enum(self, text: str, module: str = "") -> bool:
        return bool(text) and bool(self._candidates(self.enums, text, module))


NO_CONSTANTS = Constants()


@dataclass(frozen=True)
class Scope:
    """Ce qu'il faut pour lire une expression : la table des constantes et le module
    du fichier lu (une constante du même module l'emporte)."""

    constants: Constants = NO_CONSTANTS
    module: str = ""

    def value(self, expr: Expr | None) -> str | int | None:
        """La valeur d'une expression : texte, nombre, constante, concaténation de
        textes ; None quand elle ne se lit pas sans exécuter le code."""
        if expr is None:
            return None
        if expr.kind in ("text", "number"):
            return expr.value if isinstance(expr.value, (str, int)) else None
        if expr.kind == "name":
            return self.constants.value(expr.text, self.module)
        if expr.kind == "concat":
            parts = [self.value(item) for item in expr.items]
            if all(isinstance(part, str) for part in parts):
                return "".join(str(part) for part in parts)
        return None

    def text(self, expr: Expr | None) -> str | None:
        value = self.value(expr)
        return value if isinstance(value, str) else None

    def texts(self, expr: Expr | None) -> list[tuple[str, str | None]]:
        """Les éléments d'une liste (ou l'expression seule) : (texte écrit, valeur lue
        ou None)."""
        if expr is None:
            return []
        items = expr.items if expr.kind == "list" else (expr,)
        return [(item.text, self.text(item)) for item in items]


# --- Routes ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Router:
    """Une application ou un routeur créé dans le fichier : préfixe (None quand il ne
    se lit pas), `tags` et `dependencies` d'un `APIRouter(...)`, nom d'un
    `Blueprint(...)`."""

    factory: str
    prefix: str | None = ""
    tags: tuple[str, ...] = ()
    dependencies: tuple[Expr, ...] = ()
    name: str | None = None

    @property
    def framework(self) -> str | None:
        return _FRAMEWORKS.get(self.factory)


def normalize(path: str) -> str:
    return _FLASK_PARAM.sub(r"{\2}", path)


def converters(path: str | None) -> dict[str, str]:
    """Les convertisseurs Flask d'une route : `<int:id>` → `{"id": "int"}` ; sans
    convertisseur, `string`."""
    return {m.group(2): m.group(1) or "string" for m in _FLASK_PARAM.finditer(path or "")}


def join_routes(prefix: str | None, path: str | None) -> str | None:
    if prefix is None or path is None:
        return None
    parts = [p.strip("/") for p in (prefix, path) if p.strip("/")]
    return normalize("/" + "/".join(parts))


def router_from_call(call: Call, scope: Scope = Scope()) -> Router | None:
    """Le routeur créé par `X = FastAPI(...)`, `APIRouter(prefix=...)`,
    `Blueprint("nom", __name__, url_prefix=...)`…"""
    factory = call.name
    if factory not in FACTORIES:
        return None
    key = FACTORIES[factory]
    prefix: str | None = ""
    if key and key in call.named:
        prefix = scope.text(call.named[key])
    tags = tuple(
        written if read is None else read for written, read in scope.texts(call.named.get("tags"))
    )
    dependencies = call.named.get("dependencies")
    blueprint: str | None = None
    if factory == "Blueprint":
        first = first_argument(call, "name")
        blueprint = (scope.text(first) or first.text) if first is not None else None
    return Router(
        factory,
        prefix,
        tags if factory == "APIRouter" else (),
        dependencies.items if dependencies is not None and dependencies.kind == "list" else (),
        blueprint,
    )


def route_path(decorator: Call, scope: Scope = Scope()) -> str | None:
    """Le chemin écrit d'un décorateur de route (vide sans argument, None quand il ne
    se lit pas)."""
    raw = decorator.positional[0] if decorator.positional else decorator.named.get("path")
    if raw is None and decorator.name == "route":
        raw = decorator.named.get("rule")
    return scope.text(raw) if raw is not None else ""


def _verbs(expr: Expr | None, scope: Scope) -> list[str]:
    out: list[str] = []
    for _written, read in scope.texts(expr):
        if read is not None and read.lower() in HTTP_METHODS and read.upper() not in out:
            out.append(read.upper())
    return out


def entry_points(
    decorator: Call, routers: dict[str, Router], scope: Scope = Scope()
) -> list[dict[str, Any]]:
    """Les points d'entrée d'un décorateur de fonction (aucun s'il n'en pose pas)."""
    if decorator.target == "" and decorator.name == "shared_task":
        return [{"kind": "task"}]
    router = routers.get(decorator.target)
    if decorator.name == "task":
        celery = (router is not None and router.factory == "Celery") or bool(
            _CELERY_NAME.search(decorator.target)
        )
        return [{"kind": "task"}] if celery else []
    if router is None and not _ROUTER_NAME.search(decorator.target):
        return []
    prefix = router.prefix if router is not None else ""
    if decorator.name in HTTP_METHODS:
        verbs = [HTTP_METHODS[decorator.name]]
    elif decorator.name in ("route", "api_route"):
        verbs = _verbs(decorator.named.get("methods"), scope) or ["GET"]
    else:
        return []
    route = join_routes(prefix, route_path(decorator, scope))
    return [{"kind": "http", "verb": verb, "route": route} for verb in verbs]
