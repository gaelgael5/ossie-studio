"""Contrat HTTP des points d'entrée Python (ticket 4adb0ec3) : fonctions pures qui
remplissent le format commun des points d'entrée (« Conventions des schémas générés »,
docflow ossie-studio, Documentation, « Point d'entrée HTTP ») depuis ce que le parseur
`python` a lu, sans exécuter le code.

**FastAPI**
- provenance : `Query()`, `Path()`, `Body()`, `Header()`, `Cookie()`, `Form()`,
  `File()` (en valeur par défaut ou dans `Annotated[T, …]`), avec `alias=` ; un
  `Header()` sans alias change `_` en `-`, comme FastAPI. Sans marqueur : nom présent
  dans la route → chemin, `UploadFile` → formulaire, type simple (ou énumération de
  la source) → requête, autre type → corps. `Depends()`, `Security()`, `Request`,
  `Response`, `BackgroundTasks`… ne sont pas des paramètres HTTP (`in: none`) ;
- obligatoire : chemin ; marqueur sans valeur par défaut (ou `...`) ; paramètre sans
  valeur par défaut ;
- réponses : `status_code=`, `response_model=` (à défaut, l'annotation de retour ; une
  classe `…Response` n'a pas de schéma), `responses={404: {"model": Erreur}}` ;
- autorisation : `Security(dep, scopes=[…])` → une exigence par scope (FastAPI les
  exige toutes) ; `Security(dep)` sans scope garde le nom de sa dépendance en texte
  (`unresolved`), **sans en déduire de rôle** ;
- dépendances non interprétées (décision de Gael du 14/12/2026) : un `Depends(…)` —
  paramètre, `dependencies=` du décorateur ou de l'`APIRouter` du fichier — n'est pas
  une exigence d'autorisation : `Depends(get_db)` et `Depends(require_admin)` s'écrivent
  pareil, et on ne devine pas d'après le nom. Le nom de la dépendance, tel qu'écrit, va
  dans `dependencies` du point d'entrée ;
- tags : ceux de l'`APIRouter`, puis ceux du décorateur.

**Flask**
- provenance : seuls les paramètres de la route sont des paramètres HTTP, typés par
  leur convertisseur (`<int:id>` → entier, `<uuid:id>` → uuid, sinon chaîne) ; les
  autres ne viennent pas de la requête (`in: none`) ;
- autorisation : `@login_required`, `@jwt_required()` → authentification exigée sans
  rôle ; `@roles_required("a", "b")` → a **et** b ; `@roles_accepted("a", "b")` → a
  **ou** b ;
- tag : le nom du `Blueprint`.

Un nom se lit par la table des constantes de la source ; introuvable, son texte est
gardé dans `unresolved` (autorisation) ou tel quel (tag).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any

from ossie_studio.parsers.py_entrypoints import (
    FASTAPI,
    FLASK,
    Call,
    Expr,
    Router,
    Scope,
    call_of,
    converters,
    first_argument,
)

# Marqueurs FastAPI → provenance.
MARKERS = {
    "Query": "query",
    "Path": "path",
    "Body": "body",
    "Header": "header",
    "Cookie": "cookie",
    "Form": "form",
    "File": "form",
    "Depends": "none",
    "Security": "none",
}
DEPENDENCIES = frozenset({"Depends", "Security"})
# Types que FastAPI fournit lui-même : jamais des paramètres HTTP.
NOT_HTTP = frozenset(
    {"Request", "Response", "BackgroundTasks", "WebSocket", "HTTPConnection", "SecurityScopes"}
)
UPLOADS = frozenset({"UploadFile"})
# Types simples : lus dans la requête par FastAPI quand rien d'autre n'est dit.
SIMPLE = frozenset(
    {
        "str",
        "int",
        "float",
        "bool",
        "bytes",
        "Decimal",
        "UUID",
        "datetime",
        "date",
        "time",
        "timedelta",
        "Any",
    }
)
# Codes sans contenu.
NO_BODY = frozenset({204, 304})
CONVERTER_SCHEMAS: dict[str, dict[str, Any]] = {
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "uuid": {"type": "string", "format": "uuid"},
}
_ROUTE_PARAM = re.compile(r"\{(\w+)")
_STATUS_CONSTANT = re.compile(r"(?:^|\.)HTTP_(\d{3})(?:_|$)")
_RESPONSE_CLASS = re.compile(r"Response$")
FORM_URLENCODED = "application/x-www-form-urlencoded"


@dataclass(frozen=True)
class Param:
    """Un paramètre de fonction tel que lu : `kind` est celui de son type (`named`,
    `array`, `dict`, `union`, `literal`, `empty`), `names` les noms de type qui le
    composent (l'élément d'une liste, les options d'une union), `default` sa valeur
    par défaut (None : aucune), `metadata` les arguments d'`Annotated[T, …]`."""

    name: str
    kind: str = "empty"
    names: tuple[str, ...] = ()
    type_text: str = ""
    default: Expr | None = None
    metadata: tuple[Expr, ...] = ()


@dataclass(frozen=True)
class Function:
    """Ce qu'une fonction à route donne à son contrat."""

    params: tuple[Param, ...] = ()
    decorators: tuple[Call, ...] = ()
    returns_text: str = ""
    returns_name: str = ""
    returns_schema: dict[str, Any] | None = None


@dataclass
class HttpContract:
    """Les champs d'un point d'entrée HTTP (`entry`) et la provenance de chaque
    paramètre, par nom (`bindings` : `in`, `httpName`, `required`, `schema`)."""

    entry: dict[str, Any] = field(default_factory=dict)
    bindings: dict[str, dict[str, Any]] = field(default_factory=dict)


def route_parameters(route: str | None) -> set[str]:
    return set(_ROUTE_PARAM.findall(route or ""))


def status_of(expr: Expr | None, scope: Scope) -> int | None:
    """Le code HTTP d'une expression : `201`, `"201"`, `status.HTTP_201_CREATED`,
    `HTTPStatus.CREATED`, une constante de la source ; None sinon."""
    if expr is None:
        return None
    value = scope.value(expr)
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 100 <= value <= 599 else None
    if expr.kind != "name":
        return None
    match = _STATUS_CONSTANT.search(expr.text)
    if match:
        return int(match.group(1))
    owner, _, last = expr.text.rpartition(".")
    if owner.rsplit(".", 1)[-1] == "HTTPStatus" and last in HTTPStatus.__members__:
        return int(HTTPStatus[last])
    return None


# --- Provenance ------------------------------------------------------------------------------


def _marker(param: Param) -> tuple[Call | None, bool]:
    """Le marqueur FastAPI d'un paramètre et s'il est sa valeur par défaut (`= Query()`)
    plutôt que dans `Annotated[T, Query()]`."""
    for expr in param.metadata:
        call = call_of(expr)
        if call is not None and call.name in MARKERS:
            return call, False
    call = call_of(param.default)
    if call is not None and call.name in MARKERS:
        return call, True
    return None, False


def _simple(param: Param, scope: Scope) -> bool:
    if param.kind in ("empty", "literal"):
        return True
    if param.kind not in ("named", "union"):
        return False
    return all(n in SIMPLE or scope.constants.is_enum(n, scope.module) for n in param.names)


def _uploads(param: Param) -> bool:
    return param.kind in ("named", "array", "union") and any(n in UPLOADS for n in param.names)


def _file(param: Param) -> bool:
    """Un fichier envoyé : `UploadFile` ou marqueur `File()`."""
    marker, _ = _marker(param)
    return _uploads(param) or (marker is not None and marker.name == "File")


def _required(param: Param, marker: Call | None, from_default: bool) -> bool:
    if marker is not None and from_default:
        if "default_factory" in marker.named:
            return False
        inner = first_argument(marker, "default")
        return inner is None or inner.kind == "ellipsis"
    return param.default is None


def _http_name(param: Param, marker: Call | None, scope: Scope) -> str | None:
    if marker is None:
        return None
    alias = scope.text(marker.named.get("alias"))
    if alias is None and marker.name == "Header":
        convert = marker.named.get("convert_underscores")
        if not (convert is not None and convert.kind == "bool" and convert.value is False):
            alias = param.name.replace("_", "-")
    return alias if alias and alias != param.name else None


@dataclass
class _Needs:
    """Ce que demandent les dépendances d'un point d'entrée : les exigences
    d'autorisation (`Security`) et les dépendances non interprétées (`Depends`)."""

    requires: list[dict[str, Any]] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)

    def add(self, call: Call, param: Param | None, scope: Scope) -> None:
        if call.name == "Security":
            self.requires += _security_items(call, param, scope)
            return
        name = _dependency_name(call, param)
        if name not in self.dependencies:
            self.dependencies.append(name)


def _dependency_name(call: Call, param: Param | None) -> str:
    """Le nom de la dépendance d'un `Depends(…)` / `Security(…)`, tel qu'écrit."""
    dependency = first_argument(call, "dependency")
    if dependency is not None:
        return dependency.text
    if param is not None and param.type_text:
        return param.type_text  # `commons: Commons = Depends()` : la classe elle-même
    return call.text or f"{call.name}()"


def _security_items(call: Call, param: Param | None, scope: Scope) -> list[dict[str, Any]]:
    """Les exigences d'un `Security(…)` : ses scopes (tous exigés : une exigence
    chacun), sinon le nom de sa dépendance en texte."""
    if "scopes" in call.named:
        items: list[dict[str, Any]] = []
        for written, read in scope.texts(call.named["scopes"]):
            items.append({"roles": [read]} if read is not None else {"unresolved": [written]})
        if items:
            return items
    return [{"unresolved": [_dependency_name(call, param)]}]


def _fastapi_param(
    param: Param, route: set[str] | None, scope: Scope
) -> tuple[dict[str, Any], Call | None]:
    """(provenance, marqueur `Depends` / `Security`) d'un paramètre FastAPI. Route
    inconnue : un paramètre simple sans marqueur n'a pas de provenance (chemin ou
    requête, on ne devine pas)."""
    marker, from_default = _marker(param)
    if marker is not None and marker.name in DEPENDENCIES:
        return {"in": "none"}, marker
    if marker is not None:
        where: str | None = MARKERS[marker.name]
    elif param.kind == "named" and param.names and param.names[0] in NOT_HTTP:
        return {"in": "none"}, None
    elif route is not None and param.name in route:
        where = "path"
    elif _uploads(param):
        where = "form"
    elif _simple(param, scope):
        where = "query" if route is not None else None
    else:
        where = "body"
    if where is None:
        return {}, None
    binding: dict[str, Any] = {"in": where}
    http_name = _http_name(param, marker, scope)
    if http_name:
        binding["httpName"] = http_name
    if where == "path" or _required(param, marker, from_default):
        binding["required"] = True
    return binding, None


def _flask_param(param: Param, route: set[str] | None, types: dict[str, str]) -> dict[str, Any]:
    """Provenance d'un paramètre Flask : seuls ceux de la route viennent de la requête,
    typés par leur convertisseur."""
    if route is None:
        return {}
    if param.name not in route:
        return {"in": "none"}
    converter = types.get(param.name, "string")
    return {
        "in": "path",
        "required": True,
        "schema": dict(CONVERTER_SCHEMAS.get(converter, {"type": "string"})),
    }


# --- Réponses --------------------------------------------------------------------------------


def _model(value: Expr) -> dict[str, Any] | None:
    """Le `model` d'une réponse déclarée dans `responses={…}`."""
    if value.kind != "dict":
        return None
    for key, item in value.pairs:
        if key.kind == "text" and key.value == "model" and item.schema is not None:
            return {"type": item.text, "schema": item.schema}
    return None


def _responses(decorator: Call, function: Function, scope: Scope) -> list[dict[str, Any]]:
    """Les réponses déclarées par un décorateur FastAPI ; rien de déclaré : aucune (le
    contrat prendra 200 et le type de retour)."""
    response_class = bool(_RESPONSE_CLASS.search(function.returns_name))
    declared = any(k in decorator.named for k in ("status_code", "response_model", "responses"))
    if not declared and not response_class:
        return []
    out: list[dict[str, Any]] = []
    status_expr = decorator.named.get("status_code")
    status = status_of(status_expr, scope) if status_expr is not None else 200
    if status is not None:
        main: dict[str, Any] = {"status": status}
        model = decorator.named.get("response_model")
        if status in NO_BODY:
            pass
        elif model is not None:
            if model.kind != "none" and model.schema is not None:
                main.update({"type": model.text, "schema": model.schema})
        elif function.returns_schema is not None and not response_class:
            main.update({"type": function.returns_text, "schema": function.returns_schema})
        out.append(main)
    extra = decorator.named.get("responses")
    for key, value in extra.pairs if extra is not None and extra.kind == "dict" else ():
        code = status_of(key, scope)
        if code is None or any(r["status"] == code for r in out):
            continue
        item: dict[str, Any] = {"status": code}
        item.update(_model(value) or {})
        out.append(item)
    return out


# --- Autorisation ----------------------------------------------------------------------------


def _decorator_items(decorators: tuple[Call, ...], scope: Scope) -> list[dict[str, Any]]:
    """Les exigences des décorateurs d'autorisation Flask."""
    items: list[dict[str, Any]] = []
    for decorator in decorators:
        if decorator.name in ("jwt_required", "fresh_jwt_required"):
            optional = decorator.named.get("optional")
            if not (optional is not None and optional.kind == "bool" and optional.value):
                items.append({})
        elif decorator.name == "login_required":
            # Un argument (`role=` de Flask-HTTPAuth…) n'est pas lu : gardé en texte.
            written = decorator.positional or decorator.named
            items.append({"unresolved": [decorator.text]} if written else {})
        elif decorator.name == "roles_required":
            for arg in decorator.positional:
                read = scope.text(arg)
                items.append({"roles": [read]} if read is not None else {"unresolved": [arg.text]})
        elif decorator.name == "roles_accepted":
            roles: list[str] = []
            unresolved: list[str] = []
            for arg in decorator.positional:
                read = scope.text(arg)
                if read is None:
                    unresolved.append(arg.text)
                elif read not in roles:
                    roles.append(read)
            item: dict[str, Any] = {}
            if roles:
                item["roles"] = roles
            if unresolved:
                item["unresolved"] = unresolved
            if item:
                items.append(item)
    return items


def _expressions(exprs: tuple[Expr, ...], scope: Scope, needs: _Needs) -> None:
    """Les dépendances d'une liste `dependencies=[Depends(…), Security(…)]`."""
    for expr in exprs:
        call = call_of(expr)
        if call is not None and call.name in DEPENDENCIES:
            needs.add(call, None, scope)


def _list(expr: Expr | None) -> tuple[Expr, ...]:
    if expr is None:
        return ()
    return expr.items if expr.kind == "list" else (expr,)


# --- Assemblage ------------------------------------------------------------------------------


def http_contract(
    decorator: Call,
    router: Router | None,
    function: Function,
    *,
    framework: str,
    route: str | None,
    scope: Scope,
) -> HttpContract:
    """Le contrat d'un point d'entrée HTTP posé par `decorator` sur `function`."""
    contract = HttpContract()
    names = route_parameters(route) if route is not None else None
    needs = _Needs()
    if router is not None:
        _expressions(router.dependencies, scope, needs)
    if framework == FASTAPI:
        _expressions(_list(decorator.named.get("dependencies")), scope, needs)
    raw_route = None
    if framework == FLASK:
        prefix = router.prefix if router is not None else ""
        path = first_argument(decorator, "rule" if decorator.name == "route" else "path")
        raw_route = f"{prefix or ''}/{scope.text(path) or ''}"
    types = converters(raw_route)
    for param in function.params:
        if framework == FLASK:
            binding = _flask_param(param, names, types)
        else:
            binding, marker = _fastapi_param(param, names, scope)
            if marker is not None:
                needs.add(marker, param, scope)
        if binding:
            contract.bindings[param.name] = binding
    items = needs.requires + _decorator_items(function.decorators, scope)
    entry = contract.entry
    tags = list(router.tags) if router is not None else []
    if framework == FLASK and router is not None and router.name:
        tags = [router.name]
    for written, read in scope.texts(decorator.named.get("tags")):
        tag = read if read is not None else written
        if tag not in tags:
            tags.append(tag)
    if tags:
        entry["tags"] = tags
    if framework == FASTAPI:
        responses = _responses(decorator, function, scope)
        if responses:
            entry["responses"] = responses
        # Des champs de formulaire sans fichier : FastAPI les attend encodés en URL.
        forms = any(b.get("in") == "form" for b in contract.bindings.values())
        if forms and not any(_file(p) for p in function.params):
            entry["consumes"] = [FORM_URLENCODED]
    deprecated = decorator.named.get("deprecated")
    if deprecated is not None and deprecated.kind == "bool" and deprecated.value is True:
        entry["deprecated"] = True
    unique: list[dict[str, Any]] = []
    for item in items:
        if item not in unique:
            unique.append(item)
    if unique:
        entry["authorization"] = {"requires": unique}
    if needs.dependencies:
        entry["dependencies"] = needs.dependencies
    return contract
