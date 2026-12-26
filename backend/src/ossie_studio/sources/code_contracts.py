"""Le contrat OpenAPI reconstruit depuis le code (epic « Contrat OpenAPI reconstruit
depuis le code », ticket a3be8bb0).

Étape du **socle**, après les parseurs, la résolution des types et le rapprochement
avec les contrats déposés : elle lit les points d'entrée HTTP des `.extend.yaml`
(méthodes des classes) et des index de fonctions libres (`functions-<parseur>.yaml`),
et écrit **un document OpenAPI 3.1 par contrôleur** (ticket 15b74980) :

- une classe qui porte au moins un point d'entrée HTTP → `<clé de la classe>.code.openapi.yaml`,
  à côté de ses fichiers (`<clé>.schema.yaml`, `<clé>.extend.yaml`), titré du nom de la
  classe, avec son module dans `info.x-ossie-module` (quand elle est dans un module) ;
- les fonctions libres d'un fichier source (minimal API, routes hors classe) →
  `file~<chemin, « / » remplacé par « ~ »>.code.openapi.yaml` (`file_contract_key`).

Gael (13/12/2026, ticket 15b74980) : « Je préférerais que les contrats soient coupés
par controller. Plus facile de trouver les deltas. » Avant, un document par module
(`<clé du module>.code.openapi.yaml`, `source.code.openapi.yaml` hors module) mêlait
tous ses contrôleurs : la modification de l'un se perdait dans le diff du module.

Aucun vocabulaire propre à un langage : C#, Python et Java écrivent le même format
de point d'entrée (provenance des paramètres, réponses, autorisation), lu ici.

- `paths` : une opération par point d'entrée à route connue ; `operationId` unique et
  stable ; les contraintes de route (`{id:int}`, `{id?}`, `{*reste}`) sont retirées,
  la contrainte donnant le type d'un paramètre de chemin qu'aucun paramètre ne décrit.
- `components/schemas` : les schémas raw référencés, recopiés (et ceux qu'ils
  référencent) pour que le document se suffise ; aucun `$ref` vers un fichier raw.
- Sécurité : anonyme → `security: []` ; exigée → une exigence par combinaison
  (« ou » = plusieurs exigences, « et » = rôles réunis dans une même exigence) ;
  inconnue → pas de champ `security`. Les politiques et les textes non lus vont dans
  des extensions `x-ossie-…` de l'opération.
- Rien n'est perdu en silence : route inconnue → `x-ossie-unplaced` ; deux points
  d'entrée pour un même verbe et un même chemin **dans un même contrat** → le premier
  (fichier, ligne, nom) est gardé, les autres vont dans `x-ossie-collisions`. Deux
  contrôleurs qui déclarent la même route ne se gênent plus : chacun a son document
  (accepté par le ticket 15b74980).

Ces documents ne sont **pas** listés dans `contracts-index.yaml` : le rapprochement
(`contract_links.py`) ne les voit pas. Un document n'est réécrit que si son contenu
change ; celui d'une classe ou d'un fichier qui n'a plus de point d'entrée HTTP est
retiré, comme tout contrat d'un ancien découpage (par module) à la première collecte.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any

from ossie_studio.parsers.application import (
    MODULE_KEY,
    MODULE_PREFIX,
    is_extend_name,
    is_module,
    key_of,
    module_of,
)
from ossie_studio.parsers.base import OutputAction
from ossie_studio.parsers.conventions import (
    SchemaReadError,
    dump_schema,
    is_schema_name,
    load_schema,
    schema_file,
)
from ossie_studio.sources.contract_links import route_key
from ossie_studio.sources.jvm_modules import LANGUAGES as JVM_LANGUAGES
from ossie_studio.sources.module_functions import is_functions_index
from ossie_studio.sources.schema_bundle import unique_schema_name
from ossie_studio.sources.schema_resolve import REF_SOURCE_KEY

CODE_CONTRACT_SUFFIX = ".code.openapi.yaml"
# L'ancien contrat des points d'entrée hors de tout module (a3be8bb0), plus écrit depuis
# le découpage par contrôleur (15b74980) : la collecte suivante le retire, l'explorateur
# le montre encore d'ici là.
SOURCE_CONTRACT = f"source{CODE_CONTRACT_SUFFIX}"
# Clé du contrat des fonctions libres d'un fichier : le chemin du fichier, réversible,
# pour que l'explorateur range la tuile dans son dossier et retrouve son module par le
# seul nom du fichier (ses faits indexés n'en disent rien, et en ajouter demanderait de
# réindexer toutes les sources). « ~ » n'apparaît dans aucune clé de classe (lettres,
# chiffres, tirets) et presque jamais dans un chemin : un chemin qui en porte ne gêne que
# le rangement de la tuile.
FILE_CONTRACT_PREFIX = "file~"
_FILE_SEPARATOR = "~"
OPENAPI_VERSION = "3.1.0"
ORIGIN = "code"
# La source collectée, dans `info` (ticket 9ec29768) : une copie déposée du document garde
# ainsi de quoi ouvrir sa classe dans l'explorateur raw et ses fichiers dans la forge ;
# une version marquée depuis raw connaît déjà sa source.
SOURCE_NAME_KEY = "x-ossie-source-name"

_VERBS = ("GET", "PUT", "POST", "DELETE", "OPTIONS", "HEAD", "PATCH", "TRACE")
_COMPONENT_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_OPERATION_ID = re.compile(r"[^A-Za-z0-9]+")
# Schéma par défaut de l'application, quand le code ne nomme aucun schéma
# d'authentification.
DEFAULT_SCHEME = "default"
# Au-delà, les combinaisons de rôles ne sont pas développées (voir `_security`).
_MAX_REQUIREMENTS = 64
# Contrainte de route → type du paramètre de chemin, quand aucun paramètre ne le
# déclare (noms usuels : ASP.NET Core, Flask/Werkzeug, Spring).
_CONSTRAINT_TYPES: dict[str, dict[str, Any]] = {
    "int": {"type": "integer", "format": "int32"},
    "long": {"type": "integer", "format": "int64"},
    "integer": {"type": "integer"},
    "decimal": {"type": "number"},
    "double": {"type": "number", "format": "double"},
    "float": {"type": "number", "format": "float"},
    "bool": {"type": "boolean"},
    "guid": {"type": "string", "format": "uuid"},
    "uuid": {"type": "string", "format": "uuid"},
    "datetime": {"type": "string", "format": "date-time"},
    "alpha": {"type": "string"},
    "path": {"type": "string"},
}
# Extensions des schémas raw gardées dans les `components` : elles disent ce que le
# schéma standard ne dit pas (type non résolu, nullabilité inconnue, membres d'enum).
_KEPT_EXTENSIONS = frozenset(
    {"x-unresolved-type", "x-type-arity", "x-generic-type", "x-nullability", "x-enum-members"}
)
_DROPPED_KEYS = frozenset({"$id", "$schema"})


def is_code_contract(path: str) -> bool:
    return path.endswith(CODE_CONTRACT_SUFFIX) and "/" not in path


def code_contract_file(key: str) -> str:
    """Le contrat d'une classe (sa clé) ou d'un fichier (`file_contract_key`)."""
    return f"{key}{CODE_CONTRACT_SUFFIX}"


def file_contract_key(origin: str) -> str:
    """`src/Api/Program.cs` → `file~src~Api~Program.cs`."""
    return FILE_CONTRACT_PREFIX + origin.replace("/", _FILE_SEPARATOR)


def contract_origin_file(key: str) -> str | None:
    """L'inverse de `file_contract_key` ; None pour une autre clé (classe, module)."""
    if not key.startswith(FILE_CONTRACT_PREFIX):
        return None
    return key[len(FILE_CONTRACT_PREFIX) :].replace(_FILE_SEPARATOR, "/")


def _load(text: str | None) -> Any:
    if text is None:
        return None
    try:
        return load_schema(text)
    except SchemaReadError:
        return None


# --- Routes ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _RouteParam:
    name: str
    constraint: str
    optional: bool


def _route_param(inner: str) -> _RouteParam:
    """`id:int`, `id?`, `*reste`, `id=1`, `id:int?` → nom, première contrainte, facultatif."""
    text = inner.strip()
    optional = text.endswith("?")
    text = text.rstrip("?").lstrip("*")
    name, _, rest = text.partition(":")
    default = "=" in name
    name = name.split("=", 1)[0].strip()
    constraint = rest.split(":", 1)[0].split("(", 1)[0].split("=", 1)[0].strip().casefold()
    return _RouteParam(name=name, constraint=constraint, optional=optional or default)


def _route_segments(route: str) -> Iterator[tuple[bool, str]]:
    """La route en morceaux : (False, texte gardé tel quel) ou (True, intérieur d'un
    paramètre). Un paramètre se lit jusqu'à l'accolade qui ferme la sienne : une
    contrainte peut porter ses propres accolades (`{id:[0-9]{1,5}}`, et les accolades
    doublées d'ASP.NET Core, `{{2}}`, qui vont toujours par paires). Une accolade
    ouvrante jamais refermée laisse le reste de la route en texte."""
    start = 0
    while (opening := route.find("{", start)) != -1:
        depth = 0
        for index in range(opening, len(route)):
            if route[index] == "{":
                depth += 1
            elif route[index] == "}":
                depth -= 1
                if depth == 0:
                    break
        else:
            break
        yield False, route[start:opening]
        yield True, route[opening + 1 : index]
        start = index + 1
    yield False, route[start:]


def openapi_path(route: str) -> tuple[str, list[_RouteParam]]:
    """Le chemin OpenAPI d'une route du code (contraintes, `?`, `*` et valeurs par
    défaut retirés), et ses paramètres dans l'ordre."""
    params: list[_RouteParam] = []
    parts: list[str] = []
    for is_param, text in _route_segments(route.strip()):
        if is_param:
            param = _route_param(text)
            params.append(param)
            text = "{" + param.name + "}"
        parts.append(text)
    path = "/" + "".join(parts).strip("/")
    return re.sub(r"/{2,}", "/", path), params


# --- Schémas recopiés dans `components` ----------------------------------------------------


@dataclass
class _Components:
    """Les schémas raw recopiés dans un document : clé raw → nom de composant."""

    final: Mapping[str, str]
    names: dict[str, str] = field(default_factory=dict)
    schemas: dict[str, Any] = field(default_factory=dict)
    missing: set[str] = field(default_factory=set)
    _taken: set[str] = field(default_factory=set)
    _pending: list[str] = field(default_factory=list)

    def ref(self, target: str) -> dict[str, Any]:
        """`$ref` OpenAPI d'une référence raw (`clé.schema.yaml`, avec ou sans
        fragment) ; le schéma est recopié. Une cible absente de raw garde son nom en
        extension, sans `$ref` cassé."""
        file, _, fragment = target.partition("#")
        if not is_schema_name(file) or file not in self.final:
            self.missing.add(target)
            return {"x-unresolved-ref": target}
        key = key_of(file)
        name = self._name(key)
        pointer = f"#/components/schemas/{name}"
        if fragment.startswith("/"):
            pointer += fragment
        return {"$ref": pointer}

    def _name(self, key: str) -> str:
        if key in self.names:
            return self.names[key]
        data = _load(self.final.get(schema_file(key)))
        title = data.get("title") if isinstance(data, dict) else None
        name = unique_schema_name(title, key, self._taken)
        self.names[key] = name
        self._pending.append(key)
        return name

    def resolve(self) -> None:
        """Recopie les schémas en attente, et ceux qu'ils référencent."""
        while self._pending:
            key = self._pending.pop(0)
            name = self.names[key]
            data = _load(self.final.get(schema_file(key)))
            if not isinstance(data, dict):
                self.schemas[name] = {}
                continue
            pointer = f"#/components/schemas/{name}"
            body = {k: v for k, v in data.items() if not _dropped(k)}
            self.schemas[name] = self.convert(body, local=pointer)

    def convert(self, value: Any, *, local: str = "") -> Any:
        """Un schéma raw en schéma OpenAPI : `$ref` vers raw → `components`, `$ref`
        interne réancré sous le composant, extensions propres à raw retirées. Un lien vers
        une autre source (`x-ref-source`, ticket 590c6db9 : objet d'une org Salesforce)
        n'est pas dans ce contrat : il reste le type nommé (`x-unresolved-type`), comme
        avant que le lien soit posé, sans compter parmi les schémas manquants."""
        if isinstance(value, list):
            return [self.convert(v, local=local) for v in value]
        if not isinstance(value, dict):
            return value
        out: dict[str, Any] = {}
        other_source = REF_SOURCE_KEY in value
        for k, v in value.items():
            if k == "$ref" and isinstance(v, str):
                if other_source:
                    continue
                if v.startswith("#"):
                    out[k] = (local + v[1:]) if local else v
                else:
                    out.update(self.ref(v))
            elif k in ("properties", "$defs", "patternProperties") and isinstance(v, dict):
                out[k] = {name: self.convert(s, local=local) for name, s in v.items()}
            elif _dropped(k):
                continue
            else:
                out[k] = self.convert(v, local=local)
        return out


def _dropped(key: str) -> bool:
    return key in _DROPPED_KEYS or (key.startswith("x-") and key not in _KEPT_EXTENSIONS)


# --- Points d'entrée -------------------------------------------------------------------------


@dataclass
class _Point:
    """Un point d'entrée HTTP lu dans raw : la fonction et son entrée."""

    function: dict[str, Any]
    entry: dict[str, Any]

    @property
    def file(self) -> str:
        source = self.function.get("source")
        return str(source.get("file", "")) if isinstance(source, dict) else ""

    @property
    def line(self) -> int:
        source = self.function.get("source")
        line = source.get("line") if isinstance(source, dict) else None
        return line if isinstance(line, int) else 0

    @property
    def name(self) -> str:
        return str(self.function.get("name", ""))

    @property
    def verb(self) -> str:
        return str(self.entry.get("verb", "")).upper()

    def order(self) -> tuple[str, int, str, str]:
        return (self.file, self.line, self.name, self.verb)

    def where(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "verb": self.verb}
        if self.file:
            out["file"] = self.file
        if self.line:
            out["line"] = self.line
        return out


def _http_points(functions: Any) -> Iterator[_Point]:
    for function in functions if isinstance(functions, list) else []:
        entry = function.get("entryPoint") if isinstance(function, dict) else None
        if isinstance(entry, dict) and entry.get("kind") == "http":
            if str(entry.get("verb", "")).upper() in _VERBS:
                yield _Point(function, entry)


def _family(language: str) -> str:
    """Les langages qui partagent leurs modules. Un module Gradle ou Maven est `kotlin`
    dès qu'il a le plugin Kotlin, `java` sinon ; ses classes des deux langages lui
    appartiennent (accord de Gael du 14/12/2026, ticket 72995883), comme dans la
    cartographie. Les autres langages restent séparés : un fichier TypeScript rangé dans
    le dossier d'un projet C# n'est pas une classe de ce projet."""
    return "jvm" if language in JVM_LANGUAGES else language


def _modules(final: Mapping[str, str]) -> dict[str, tuple[str, str]]:
    """Clé de module → (langage, chemin du fichier de projet)."""
    out: dict[str, tuple[str, str]] = {}
    for path, text in final.items():
        if is_schema_name(path) and is_module(data := _load(text)):
            meta = data.get(MODULE_KEY) or {}
            out[key_of(path)] = (str(data.get("x-language", "")), str(meta.get("project", "")))
    return out


@dataclass
class _Group:
    """Les points d'entrée d'un contrat : ceux d'une classe, ou les fonctions libres
    d'un fichier source."""

    title: str
    module: str | None
    class_key: str | None = None
    file: str | None = None
    points: list[_Point] = field(default_factory=list)


def _grouped(final: Mapping[str, str]) -> dict[str, _Group]:
    """Les points d'entrée HTTP de raw par contrat : clé de la classe, ou
    `file_contract_key` du fichier des fonctions libres. Le module d'une classe est
    celui du fichier de ses méthodes ; une fonction libre est lue dans l'index de son
    parseur (celles hors module n'ont pas de `.extend.yaml`), où le socle relie ses
    types comme ceux d'une méthode (ticket b4c35929)."""
    modules = _modules(final)

    def projects(language: str) -> dict[str, str]:
        family = _family(language)
        return {k: project for k, (lang, project) in modules.items() if _family(lang) == family}

    groups: dict[str, _Group] = {}
    for path in sorted(final):
        if is_extend_name(path) and not key_of(path).startswith(MODULE_PREFIX):
            document = _load(final[path])
            if not isinstance(document, dict):
                continue
            points = sorted(_http_points(document.get("methods")), key=_Point.order)
            if not points:
                continue
            key = key_of(path)
            schema = _load(final.get(schema_file(key)))
            schema = schema if isinstance(schema, dict) else {}
            language = str(schema.get("x-language", ""))
            file = next((p.file for p in points if p.file), "")
            groups[key] = _Group(
                title=str(schema.get("title") or key),
                module=module_of(file, projects(language)) if file else None,
                class_key=key,
                points=points,
            )
        elif is_functions_index(path):
            data = _load(final[path])
            if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
                continue
            language = str(data.get("language", ""))
            for origin, entry in sorted(data["files"].items()):
                functions = entry.get("functions") if isinstance(entry, dict) else None
                points = list(_http_points(functions))
                if not points:
                    continue
                # Deux chemins qui ne diffèrent que par « / » et « ~ » partagent une clé :
                # leurs points vont dans le même document plutôt que de s'écraser.
                group = groups.setdefault(
                    file_contract_key(str(origin)),
                    _Group(
                        title=str(origin),
                        module=module_of(str(origin), projects(language)),
                        file=str(origin),
                    ),
                )
                group.points.extend(points)
    return groups


# --- Opérations ------------------------------------------------------------------------------


def _reason(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return f"HTTP {status}"


def _scheme_name(name: str) -> str:
    return _COMPONENT_NAME.sub("_", name).strip("_") or DEFAULT_SCHEME


def _route_attribute(mark: Any, operation: dict[str, Any]) -> None:
    """L'attribut de route maison qui marque l'opération (ticket 59235e4e). Gael veut
    savoir quelles opérations sont exposées à l'extérieur ; Ossie ne devine pas ce que
    veut dire le nom de l'attribut : il le donne tel quel, avec la description de sa
    classe, sans l'interpréter."""
    if not isinstance(mark, dict) or not isinstance(mark.get("name"), str):
        return
    operation["x-ossie-route-attribute"] = mark["name"]
    if isinstance(mark.get("description"), str) and mark["description"]:
        operation["x-ossie-route-attribute-description"] = mark["description"]
    if mark.get("inferred") is True:
        operation["x-ossie-route-inferred"] = True


def _dependencies(names: Any, operation: dict[str, Any]) -> None:
    """Les dépendances non interprétées du point d'entrée (FastAPI `Depends(…)`),
    données telles quelles : elles ne disent rien de l'autorisation (décision de Gael
    du 14/12/2026) — `get_db` et `require_admin` s'écrivent pareil."""
    kept = [n for n in names or [] if isinstance(n, str) and n]
    if kept:
        operation["x-ossie-dependencies"] = kept


def _security_scheme(name: str) -> dict[str, Any]:
    """Le schéma de sécurité déduit d'un nom (le code ne dit pas comment il
    s'authentifie) : `Basic` → http basic, un cookie → clé dans un cookie, sinon
    jeton porteur ; toujours marqué déduit."""
    lowered = name.casefold()
    if "basic" in lowered:
        scheme: dict[str, Any] = {"type": "http", "scheme": "basic"}
    elif "cookie" in lowered:
        scheme = {"type": "apiKey", "in": "cookie", "name": name}
    else:
        scheme = {"type": "http", "scheme": "bearer"}
    if name == DEFAULT_SCHEME:
        scheme["description"] = (
            "Schéma d'authentification par défaut de l'application : le code n'en nomme "
            "aucun, son type est supposé."
        )
    scheme["x-ossie-inferred"] = True
    return scheme


def _security(
    authorization: Any, schemes: dict[str, dict[str, Any]], operation: dict[str, Any]
) -> None:
    """Pose `security` (et les extensions d'autorisation) sur une opération.
    Exigences reliées par « et », rôles d'une exigence par « ou » : une exigence
    OpenAPI par combinaison d'un rôle de chaque exigence, pour chaque schéma
    d'authentification nommé (l'un d'eux suffit)."""
    if not isinstance(authorization, dict):
        return  # inconnue : jamais `security: []`
    if authorization.get("anonymous") is True:
        operation["security"] = []
        return
    items = [i for i in authorization.get("requires") or [] if isinstance(i, dict)]
    if not items:
        return
    names: list[str] = []
    policies: list[str] = []
    unresolved: list[str] = []
    choices: list[list[str]] = []
    for item in items:
        for scheme in item.get("schemes") or []:
            if _scheme_name(str(scheme)) not in names:
                names.append(_scheme_name(str(scheme)))
        if isinstance(item.get("policy"), str) and item["policy"] not in policies:
            policies.append(item["policy"])
        unresolved += [str(t) for t in item.get("unresolved") or [] if str(t) not in unresolved]
        roles = [str(r) for r in item.get("roles") or []]
        if roles:
            choices.append(roles)
    names = names or [DEFAULT_SCHEME]
    combos: list[list[str]] = []
    count = 1
    for roles in choices:
        count *= len(roles)
    if count <= _MAX_REQUIREMENTS:
        for combo in itertools.product(*choices):
            roles = sorted(set(combo))
            if roles not in combos:
                combos.append(roles)
    else:
        combos = [[]]
        operation["x-ossie-roles"] = [list(roles) for roles in choices]
    requirements: list[dict[str, list[str]]] = []
    for name in names:
        schemes.setdefault(name, _security_scheme(name))
        requirements += [{name: roles} for roles in combos]
    operation["security"] = requirements
    if policies:
        operation["x-ossie-policies"] = policies
    if unresolved:
        operation["x-ossie-authorization-unresolved"] = unresolved


def _parameters(
    point: _Point,
    route_params: list[_RouteParam],
    components: _Components,
    operation: dict[str, Any],
) -> None:
    """Paramètres et corps d'une opération, d'après la provenance écrite par le
    parseur. Sans provenance : chemin si le nom est dans la route, sinon le paramètre
    est listé à part (on ne devine pas)."""
    in_route = {p.name: p for p in route_params}
    entry = point.entry
    consumes = [str(c) for c in entry.get("consumes") or []]
    parameters: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    body: dict[str, Any] | None = None
    form: dict[str, Any] = {}
    form_required: list[str] = []
    unplaced: list[dict[str, Any]] = []
    for param in point.function.get("parameters") or []:
        if not isinstance(param, dict) or not param.get("name"):
            continue
        where = param.get("in")
        name = str(param.get("httpName") or param["name"])
        if where is None and name in in_route:
            where = "path"
        schema = components.convert(param.get("schema") or {})
        if where == "none":
            continue
        if where in ("path", "query", "header", "cookie"):
            if where == "path" and name not in in_route:
                unplaced.append({"name": name, "in": where, "reason": "not-in-route"})
                continue
            if (where, name) in seen:
                continue
            seen.add((where, name))
            item: dict[str, Any] = {"name": name, "in": where, "schema": schema}
            if where == "path":
                item["required"] = True
                if in_route[name].optional:
                    item["x-ossie-optional-segment"] = True
            elif param.get("required") is True:
                item["required"] = True
            parameters.append(item)
        elif where == "body" and body is None:
            body = {"content": {mt: {"schema": schema} for mt in consumes or ["application/json"]}}
            if param.get("required") is True:
                body["required"] = True
        elif where == "form":
            form[name] = schema
            if param.get("required") is True:
                form_required.append(name)
        else:
            unplaced.append({"name": name, "in": where or "unknown", "reason": "unplaced"})
    # Paramètres de la route qu'aucun paramètre ne décrit : de chemin, typés par leur
    # contrainte (chaîne sans contrainte connue).
    for route_param in route_params:
        if ("path", route_param.name) in seen:
            continue
        seen.add(("path", route_param.name))
        item = {
            "name": route_param.name,
            "in": "path",
            "required": True,
            "schema": dict(_CONSTRAINT_TYPES.get(route_param.constraint, {"type": "string"})),
        }
        if route_param.optional:
            item["x-ossie-optional-segment"] = True
        parameters.append(item)
    if parameters:
        operation["parameters"] = parameters
    if body is None and form:
        form_schema: dict[str, Any] = {"type": "object", "properties": form}
        if form_required:
            form_schema["required"] = form_required
        media = [c for c in consumes if "form" in c] or ["multipart/form-data"]
        body = {"content": {mt: {"schema": form_schema} for mt in media}}
    elif body is not None and form:
        unplaced += [{"name": n, "in": "form", "reason": "body-already-set"} for n in form]
    if body is not None:
        operation["requestBody"] = body
    if unplaced:
        operation["x-ossie-unplaced-parameters"] = unplaced


def _responses(point: _Point, components: _Components) -> dict[str, Any]:
    """Les réponses déclarées ; à défaut, 200 avec le type de retour (ou sans
    contenu)."""
    produces = [str(p) for p in point.entry.get("produces") or []] or ["application/json"]
    declared = [r for r in point.entry.get("responses") or [] if isinstance(r, dict)]
    if not declared:
        returns = point.function.get("returns")
        schema = returns.get("schema") if isinstance(returns, dict) else None
        declared = [{"status": 200, "schema": schema} if schema else {"status": 200}]
    out: dict[str, Any] = {}
    for response in declared:
        status = response.get("status")
        if not isinstance(status, int):
            continue
        item: dict[str, Any] = {"description": _reason(status)}
        if isinstance(response.get("schema"), dict):
            schema = components.convert(response["schema"])
            item["content"] = {mt: {"schema": schema} for mt in produces}
        out[str(status)] = item
    return out or {"default": {"description": "Réponse non déclarée"}}


def _operation_id(point: _Point, taken: set[str]) -> str:
    """`<tag>_<nom>` (nom seul sans tag), réduit aux lettres et chiffres ; un nom déjà
    pris reçoit le verbe, puis un numéro."""
    tags = point.entry.get("tags") or []
    raw = f"{tags[0]}_{point.name}" if tags else point.name
    base = _OPERATION_ID.sub("_", raw).strip("_") or point.verb.lower()
    candidate = base
    if candidate in taken:
        candidate = f"{base}_{point.verb.lower()}"
    n = 2
    while candidate in taken:
        candidate, n = f"{base}_{point.verb.lower()}_{n}", n + 1
    taken.add(candidate)
    return candidate


def build_contract(
    points: list[_Point],
    final: Mapping[str, str],
    *,
    title: str,
    module: str | None,
    class_key: str | None = None,
    file: str | None = None,
    source_name: str = "",
) -> dict[str, Any]:
    """Le document OpenAPI 3.1 d'un groupe de points d'entrée : ceux de la classe
    `class_key`, ou les fonctions libres du fichier `file`."""
    components = _Components(final)
    schemes: dict[str, dict[str, Any]] = {}
    paths: dict[str, dict[str, Any]] = {}
    tags: set[str] = set()
    unplaced: list[dict[str, Any]] = []
    collisions: dict[tuple[str, str], dict[str, Any]] = {}
    kept: dict[tuple[str, str], _Point] = {}
    taken: set[str] = set()
    placed: list[tuple[str, _Point, list[_RouteParam]]] = []
    for point in sorted(points, key=_Point.order):
        route = point.entry.get("route")
        if not isinstance(route, str):
            unplaced.append({**point.where(), "reason": "route-unknown"})
            continue
        path, route_params = openapi_path(route)
        slot = (point.verb, route_key(path))
        if slot in kept:
            collision = collisions.setdefault(
                slot, {"verb": point.verb, "path": path, "kept": kept[slot].where(), "dropped": []}
            )
            collision["dropped"].append(point.where())
            continue
        kept[slot] = point
        placed.append((path, point, route_params))
    for path, point, route_params in sorted(placed, key=lambda p: (p[0], p[1].verb)):
        operation: dict[str, Any] = {"operationId": _operation_id(point, taken)}
        point_tags = [str(t) for t in point.entry.get("tags") or []]
        if point_tags:
            operation["tags"] = point_tags
            tags.update(point_tags)
        description = point.function.get("description")
        if isinstance(description, str) and description:
            operation["summary"] = description.split("\n", 1)[0][:200]
            operation["description"] = description
        _parameters(point, route_params, components, operation)
        operation["responses"] = _responses(point, components)
        _security(point.entry.get("authorization"), schemes, operation)
        _dependencies(point.entry.get("dependencies"), operation)
        if point.entry.get("deprecated") is True:
            operation["deprecated"] = True
        if isinstance(point.entry.get("area"), str):
            operation["x-ossie-area"] = point.entry["area"]
        _route_attribute(point.entry.get("routeAttribute"), operation)
        operation["x-ossie-function"] = point.name
        source: dict[str, Any] = {"file": point.file} if point.file else {}
        if point.line:
            source["line"] = point.line
        if source:
            operation["x-ossie-source"] = source
        paths.setdefault(path, {})[point.verb.lower()] = operation
    components.resolve()
    info: dict[str, Any] = {
        "title": title,
        "version": "0.0.0",
        "description": "Contrat reconstruit depuis le code par la collecte : il décrit ce "
        "que le code déclare, pas un contrat publié.",
        "x-ossie-origin": ORIGIN,
    }
    if module:
        info["x-ossie-module"] = schema_file(module)
    # La classe ou le fichier d'origine : ce qui distingue un contrat d'un autre depuis
    # le découpage par contrôleur (ticket 15b74980).
    if class_key:
        info["x-ossie-class"] = schema_file(class_key)
    if file:
        info["x-ossie-file"] = file
    if source_name:
        info[SOURCE_NAME_KEY] = source_name
    document: dict[str, Any] = {"openapi": OPENAPI_VERSION, "info": info, "paths": paths}
    component_block: dict[str, Any] = {}
    if components.schemas:
        component_block["schemas"] = components.schemas
    if schemes:
        component_block["securitySchemes"] = schemes
    if component_block:
        document["components"] = component_block
    if tags:
        document["tags"] = [{"name": t} for t in sorted(tags)]
    if unplaced:
        document["x-ossie-unplaced"] = unplaced
    if collisions:
        document["x-ossie-collisions"] = [collisions[k] for k in sorted(collisions)]
    if components.missing:
        document["x-ossie-missing-schemas"] = sorted(components.missing)
    return document


def sync_code_contracts(
    existing: Mapping[str, str],
    writes: list[OutputAction],
    deletes: list[str],
    source: str = "",
) -> tuple[list[OutputAction], list[str]]:
    """`existing` : `raw/` avant la collecte ; `writes`/`deletes` : actions de la
    collecte. Rend les actions complétées des contrats reconstruits : écrits quand
    leur contenu change, retirés quand leur classe ou leur fichier n'a plus de point
    d'entrée HTTP. Tout autre `*.code.openapi.yaml` de la racine, dont les contrats
    par module d'avant le ticket 15b74980, est retiré. `source` : la source collectée,
    nommée dans chaque contrat."""
    removed = set(deletes)
    before = {path: text for path, text in existing.items() if path not in removed}
    final = dict(before)
    final.update({action.path: action.content for action in writes})

    wanted: dict[str, str] = {}
    for key, group in _grouped(final).items():
        document = build_contract(
            group.points,
            final,
            title=group.title,
            module=group.module,
            class_key=group.class_key,
            file=group.file,
            source_name=source,
        )
        wanted[code_contract_file(key)] = dump_schema(document)

    new_writes = [a for a in writes if not is_code_contract(a.path)]
    new_deletes = list(deletes)
    for path, text in sorted(wanted.items()):
        if before.get(path) != text:
            new_writes.append(OutputAction(path=path, content=text))
    for path in sorted(final):
        if is_code_contract(path) and path not in wanted:
            new_deletes.append(path)
    return new_writes, new_deletes
