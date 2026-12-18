"""Les méthodes d'un contrat, lues pour être comparées (ticket docflow e4e7018f, epic
041b09e0 « Associer des contrats : le même contrat vu sous plusieurs vues »).

Chaque format donne le même modèle (`MethodSpec`) : une méthode, ses parties (`Section` :
paramètres, corps, réponses, entrée, sortie…) et, dans chaque partie, ses champs à plat
(`FieldSpec`, un chemin `auteur.nom`, `tags[]`). La comparaison (`compare.py`) ne connaît
que ce modèle : un autre format (fichiers, messages, ticket 2 de l'epic) s'y ajoute en
écrivant sa lecture ici, sans toucher à la comparaison ni à l'écran.

Ce qu'est une « méthode » selon le format (ticket e4e7018f) :

- **OpenAPI** : verbe + chemin. Les chemins se comparent sans le nom des paramètres de
  chemin (`/livres/{id}` = `/livres/{livreId}`) : la clé remplace chaque `{…}` par `{}`, et
  un paramètre de chemin se compare par sa **place** dans le chemin, pas par son nom ;
- **GraphQL** : l'opération, `Query.x`, `Mutation.x`, `Subscription.x` ;
- **WSDL** : l'opération (son nom, toutes interfaces confondues) ;
- **Avro** : le type nommé (record, error, enum, fixed), par son nom complet.

Les schémas sont dépliés champ par champ, `$ref` internes résolus (`#/…` d'OpenAPI, types
nommés de GraphQL et du XSD d'un WSDL). Un `$ref` vers un autre fichier n'est pas suivi :
un contrat déposé est un fichier seul ; le champ garde la cible comme type
(`ref:livre.yaml`), si bien que deux contrats qui citent la même cible restent pareils.
Le dépliage s'arrête à `MAX_DEPTH` niveaux et à `MAX_FIELDS` champs par partie (un schéma
GraphQL se cite lui-même sans fin, `Livre.auteur.livres…`) : un type déjà en cours de
dépliage n'est pas redéplié.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.contrats.format import FORMAT_AVRO, FORMAT_GRAPHQL, FORMAT_OPENAPI, FORMAT_WSDL
from ossie_studio.contrats.pdf.api import TypeText
from ossie_studio.contrats.pdf.avro import AvroType, avro_view
from ossie_studio.contrats.pdf.wsdl import FieldView as WsdlField
from ossie_studio.contrats.pdf.wsdl import MessageView, StructureView, TypeView, wsdl_view
from ossie_studio.parsers import avro, graphql, openapi, wsdl
from ossie_studio.parsers.base import ParserError
from ossie_studio.parsers.graphql import GraphQLSchema, TypeRef

# Niveaux de champs dépliés sous une partie, et champs gardés par partie : assez pour les
# corps réels d'une API (quelques niveaux), borné pour un schéma qui se cite lui-même.
MAX_DEPTH = 6
MAX_FIELDS = 500
# Clé du champ « la partie entière » (le corps lui-même, le résultat d'une opération
# GraphQL) : son type change quand un objet devient une liste.
ROOT_FIELD = "$"

_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_PATH_PARAM = re.compile(r"\{[^}]*\}")
_GRAPHQL_ROOTS = ("query", "mutation", "subscription")


@dataclass(frozen=True)
class FieldSpec:
    """Un champ d'une partie : `key` sert à apparier les deux côtés, `label` s'affiche
    (un paramètre de chemin s'apparie par sa place et s'affiche par son nom). `type` est le
    type de base (`string`, `Livre`, `[Livre!]`) ; `format` sa précision (`int64`,
    `date-time`), dont un écart ne compte que pour « presque pareil »."""

    key: str
    label: str
    type: str
    required: bool = False
    format: str = ""
    description: str = ""


@dataclass(frozen=True)
class Section:
    """Une partie d'une méthode. `kind` dit laquelle (l'écran la nomme) et `name` la
    précise (le code d'une réponse, le nom d'une faute). Une partie `outcome` est une issue
    possible (code de réponse, faute) : qu'elle manque d'un côté rend la méthode
    « différente » ; ailleurs, une partie absente compte comme une partie sans champ."""

    kind: str
    name: str = ""
    fields: tuple[FieldSpec, ...] = ()
    outcome: bool = False
    truncated: bool = False

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.name}" if self.name else self.kind


@dataclass(frozen=True)
class MethodSpec:
    key: str
    label: str
    sections: tuple[Section, ...] = ()
    description: str = ""


class _Fields:
    """Les champs d'une partie, en cours de dépliage (bornés par `MAX_FIELDS`)."""

    def __init__(self) -> None:
        self.items: dict[str, FieldSpec] = {}
        self.truncated = False

    def add(self, item: FieldSpec) -> bool:
        if len(self.items) >= MAX_FIELDS:
            self.truncated = True
            return False
        self.items.setdefault(item.key, item)
        return True

    def section(self, kind: str, name: str = "", *, outcome: bool = False) -> Section:
        return Section(kind, name, tuple(self.items.values()), outcome, self.truncated)


def _join(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


def _words(*texts: Any) -> str:
    return " ".join(" ".join(t.split()) for t in texts if isinstance(t, str) and t.strip())


# --- OpenAPI ---------------------------------------------------------------------------------


class _OpenApi:
    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc

    def resolve(self, node: Any) -> tuple[Any, str]:
        """Le nœud désigné par un `$ref` interne (suivi de proche en proche), et le dernier
        `$ref` suivi ; un `$ref` vers un autre fichier, ou introuvable, n'est pas suivi."""
        ref = ""
        for _ in range(16):
            target = node.get("$ref") if isinstance(node, dict) else None
            if not isinstance(target, str) or not target.startswith("#/"):
                return node, ref
            found: Any = self.doc
            for token in target[2:].split("/"):
                token = token.replace("~1", "/").replace("~0", "~")
                found = found.get(token) if isinstance(found, dict) else None
            if found is None:
                return {"$ref": target, "x-unresolved": True}, target
            node, ref = found, target
        return node, ref

    def merged(self, node: Any, depth: int = 0) -> dict[str, Any]:
        """Le schéma, `allOf` fondu : propriétés et obligations réunies (un `allOf` qui se
        cite lui-même s'arrête à `MAX_DEPTH`)."""
        schema, _ = self.resolve(node)
        if not isinstance(schema, dict):
            return {}
        parts = schema.get("allOf")
        if not isinstance(parts, list) or depth >= MAX_DEPTH:
            return schema
        props: dict[str, Any] = {}
        required: list[str] = []
        out = {k: v for k, v in schema.items() if k != "allOf"}
        for part in [out, *(self.merged(p, depth + 1) for p in parts)]:
            if isinstance(part.get("properties"), dict):
                props.update(part["properties"])
            if isinstance(part.get("required"), list):
                required += [r for r in part["required"] if isinstance(r, str)]
            for k in ("type", "items", "format"):
                if k in part and k not in out:
                    out[k] = part[k]
        if props:
            out["properties"] = props
            out.setdefault("type", "object")
        out["required"] = required
        return out

    def type_of(self, node: Any) -> tuple[str, str]:
        schema = self.merged(node)
        raw_ref = node.get("$ref") if isinstance(node, dict) else None
        if isinstance(raw_ref, str) and not raw_ref.startswith("#/"):
            return f"ref:{raw_ref}", ""
        if schema.get("x-unresolved"):
            return f"ref:{schema.get('$ref')}", ""
        kind = schema.get("type")
        if isinstance(kind, list):
            # OpenAPI 3.1 : `[string, "null"]` dit seulement « peut être nul ».
            kinds = [k for k in kind if isinstance(k, str) and k != "null"]
            kind = "|".join(kinds) if kinds else "null"
        if not isinstance(kind, str) or not kind:
            if isinstance(schema.get("properties"), dict):
                kind = "object"
            elif "items" in schema:
                kind = "array"
            elif "oneOf" in schema:
                kind = "oneOf"
            elif "anyOf" in schema:
                kind = "anyOf"
            else:
                kind = "any"
        fmt = schema.get("format")
        return kind, fmt if isinstance(fmt, str) else ""

    def flatten(
        self, node: Any, prefix: str, out: _Fields, depth: int, stack: tuple[str, ...]
    ) -> None:
        _, ref = self.resolve(node)
        if depth >= MAX_DEPTH or (ref and ref in stack):
            return
        inner = (*stack, ref) if ref else stack
        schema = self.merged(node)
        props = schema.get("properties")
        required = set(schema.get("required") or ())
        for name, sub in props.items() if isinstance(props, dict) else ():
            path = _join(prefix, str(name))
            kind, fmt = self.type_of(sub)
            desc = self.merged(sub).get("description")
            if not out.add(FieldSpec(path, path, kind, name in required, fmt, _words(desc))):
                return
            self.flatten(sub, path, out, depth + 1, inner)
        items = schema.get("items")
        if items is not None:
            path = f"{prefix}[]"
            kind, fmt = self.type_of(items)
            if out.add(FieldSpec(path, path, kind, False, fmt)):
                self.flatten(items, path, out, depth + 1, inner)

    def body(self, content: Any, kind: str, name: str, *, required: bool, outcome: bool) -> Section:
        out = _Fields()
        media = content if isinstance(content, dict) else {}
        chosen = media.get("application/json")
        if chosen is None:
            chosen = next((v for k, v in media.items() if "json" in str(k)), None)
        if chosen is None and media:
            chosen = next(iter(media.values()))
        schema = chosen.get("schema") if isinstance(chosen, dict) else None
        if schema is not None:
            kind_, fmt = self.type_of(schema)
            out.add(FieldSpec(ROOT_FIELD, ROOT_FIELD, kind_, required, fmt))
            self.flatten(schema, "", out, 0, ())
        return out.section(kind, name, outcome=outcome)

    def parameters(self, route: str, item: dict[str, Any], op: dict[str, Any]) -> Section:
        found: dict[tuple[str, str], dict[str, Any]] = {}
        for group in (item.get("parameters"), op.get("parameters")):
            for raw_param in group if isinstance(group, list) else ():
                param, _ = self.resolve(raw_param)
                if isinstance(param, dict) and isinstance(param.get("name"), str):
                    found[(str(param.get("in", "")), param["name"])] = param
        places = [m.group(0)[1:-1] for m in _PATH_PARAM.finditer(route)]
        out = _Fields()
        for (where, name), param in found.items():
            # Un paramètre de chemin s'apparie par sa place : `{id}` et `{livreId}` sont le
            # même paramètre quand ils sont au même endroit du chemin.
            key = (
                f"path#{places.index(name) + 1}"
                if where == "path" and name in places
                else f"{where}:{name}"
            )
            kind, fmt = self.type_of(param.get("schema", {}))
            required = bool(param.get("required")) or where == "path"
            out.add(
                FieldSpec(
                    key, f"{where}:{name}", kind, required, fmt, _words(param.get("description"))
                )
            )
        return out.section("parameters")

    def methods(self) -> dict[str, MethodSpec]:
        out: dict[str, MethodSpec] = {}
        paths = self.doc.get("paths")
        for route, item in paths.items() if isinstance(paths, dict) else ():
            item, _ = self.resolve(item)
            if not isinstance(item, dict):
                continue
            for verb in _HTTP_METHODS:
                op = item.get(verb)
                if not isinstance(op, dict):
                    continue
                key = f"{verb.upper()} {_PATH_PARAM.sub('{}', str(route))}"
                if key in out:
                    continue
                sections = [self.parameters(str(route), item, op)]
                body, _ = self.resolve(op.get("requestBody"))
                if isinstance(body, dict):
                    required = bool(body.get("required"))
                    sections.append(
                        self.body(
                            body.get("content"), "request", "", required=required, outcome=False
                        )
                    )
                responses = op.get("responses")
                for code, response in responses.items() if isinstance(responses, dict) else ():
                    response, _ = self.resolve(response)
                    content = response.get("content") if isinstance(response, dict) else None
                    sections.append(
                        self.body(content, "response", str(code), required=True, outcome=True)
                    )
                label = f"{verb.upper()} {route}"
                out[key] = MethodSpec(
                    key, label, tuple(sections), _words(op.get("summary"), op.get("description"))
                )
        return out


def openapi_methods(raw: bytes) -> dict[str, MethodSpec]:
    return _OpenApi(openapi.load_document(raw)).methods()


# --- GraphQL ---------------------------------------------------------------------------------


def _gql_text(ref: TypeRef) -> str:
    """Le type écrit comme en GraphQL, sans le `!` de tête (l'obligation est à part)."""

    def write(r: TypeRef) -> str:
        if r.kind == "non_null" and r.of is not None:
            return f"{write(r.of)}!"
        if r.kind == "list" and r.of is not None:
            return f"[{write(r.of)}]"
        return r.name

    return write(ref.of) if ref.kind == "non_null" and ref.of is not None else write(ref)


def _gql_named(ref: TypeRef) -> str:
    while ref.of is not None:
        ref = ref.of
    return ref.name


class _GraphQl:
    def __init__(self, schema: GraphQLSchema) -> None:
        self.schema = schema

    def flatten(
        self, type_name: str, prefix: str, out: _Fields, depth: int, stack: tuple[str, ...]
    ) -> None:
        found = self.schema.types.get(type_name)
        if found is None or found.kind not in ("object", "interface", "input"):
            return
        if depth >= MAX_DEPTH or type_name in stack:
            return
        for f in found.fields:
            path = _join(prefix, f.name)
            if not out.add(
                FieldSpec(
                    path,
                    path,
                    _gql_text(f.type),
                    f.type.kind == "non_null",
                    "",
                    _words(f.description),
                )
            ):
                return
            self.flatten(_gql_named(f.type), path, out, depth + 1, (*stack, type_name))

    def methods(self) -> dict[str, MethodSpec]:
        out: dict[str, MethodSpec] = {}
        for root in _GRAPHQL_ROOTS:
            found = self.schema.types.get(self.schema.roots.get(root, ""))
            for op in found.fields if found is not None else ():
                key = f"{root.capitalize()}.{op.name}"
                args = _Fields()
                for a in op.args:
                    args.add(
                        FieldSpec(
                            a.name,
                            a.name,
                            _gql_text(a.type),
                            a.type.kind == "non_null",
                            "",
                            _words(a.description),
                        )
                    )
                    self.flatten(_gql_named(a.type), a.name, args, 1, ())
                result = _Fields()
                result.add(
                    FieldSpec(
                        ROOT_FIELD, ROOT_FIELD, _gql_text(op.type), op.type.kind == "non_null"
                    )
                )
                self.flatten(_gql_named(op.type), "", result, 0, ())
                sections = (args.section("arguments"), result.section("result"))
                out[key] = MethodSpec(key, key, sections, _words(op.description))
        return out


def graphql_methods(filename: str, raw: bytes) -> dict[str, MethodSpec]:
    return _GraphQl(graphql.read_contract(filename, raw)).methods()


# --- WSDL ------------------------------------------------------------------------------------


def _type_text(text: TypeText | None) -> str:
    return f"{text['before']}{text['name']}{text['after']}" if text else ""


class _Wsdl:
    def __init__(self, types: list[TypeView]) -> None:
        self.by_anchor = {t["anchor"]: t for t in types}

    def structure(self, text: TypeText | None) -> StructureView | None:
        found = self.by_anchor.get(text["anchor"]) if text and text["anchor"] else None
        return found if found is not None and found["kind"] != "simple" else None

    def fields(
        self,
        structure: StructureView | None,
        prefix: str,
        out: _Fields,
        depth: int,
        stack: tuple[str, ...],
    ) -> None:
        if structure is None or depth >= MAX_DEPTH:
            return
        # Une extension reprend les champs de son type de base ; un élément « de type X »
        # (`<element type="X"/>`) a les champs de X, que la vue des types ne recopie pas.
        follow = structure["derivation"] == "extension" or (
            structure["derivation"] == "type" and not structure["fields"]
        )
        if follow:
            base = structure["base"]
            if base and base["anchor"] not in stack:
                self.fields(self.structure(base), prefix, out, depth, (*stack, base["anchor"]))
        for f in structure["fields"]:
            if not self.field(f, prefix, out, depth, stack):
                return

    def field(
        self, f: WsdlField, prefix: str, out: _Fields, depth: int, stack: tuple[str, ...]
    ) -> bool:
        path = _join(prefix, f"@{f['name']}" if f["attribute"] else f["name"])
        kind = _type_text(f["type"]) + ("[]" if f["repeated"] else "")
        if not out.add(FieldSpec(path, path, kind, f["required"], "", _words(f["description"]))):
            return False
        if f["fields"]:
            for sub in f["fields"]:
                if not self.field(sub, path, out, depth + 1, stack):
                    return False
            return True
        anchor = f["type"]["anchor"]
        if anchor and anchor not in stack:
            self.fields(self.structure(f["type"]), path, out, depth + 1, (*stack, anchor))
        return True

    def message(
        self, message: MessageView | None, kind: str, name: str = "", *, outcome: bool = False
    ) -> Section:
        out = _Fields()
        for part in message["parts"] if message else ():
            out.add(FieldSpec(part["name"], part["name"], _type_text(part["type"]), True))
            structure = part["structure"] or self.structure(part["type"])
            anchor = part["type"]["anchor"]
            self.fields(structure, part["name"], out, 1, (anchor,) if anchor else ())
        return out.section(kind, name, outcome=outcome)


def wsdl_methods(raw: bytes) -> dict[str, MethodSpec]:
    view = wsdl_view(wsdl.read_wsdl(raw))
    reader = _Wsdl(view["types"])
    out: dict[str, MethodSpec] = {}
    for interface in view["interfaces"]:
        for op in interface["operations"]:
            if op["name"] in out:
                continue
            sections = [
                reader.message(op["input"], "input"),
                reader.message(op["output"], "output"),
            ]
            sections += [reader.message(f, "fault", f["name"], outcome=True) for f in op["faults"]]
            out[op["name"]] = MethodSpec(
                op["name"], op["name"], tuple(sections), _words(op["description"])
            )
    return out


# --- Avro ------------------------------------------------------------------------------------


def _avro_text(found: AvroType) -> str:
    return "".join(_type_text(p) for p in found["parts"])


def avro_methods(filename: str, raw: bytes) -> dict[str, MethodSpec]:
    """Un type nommé par méthode ; ses champs ne sont pas dépliés plus bas : un type cité
    est lui-même une ligne du tableau."""
    view = avro_view(avro.read_contract(filename, raw))
    out: dict[str, MethodSpec] = {}
    for t in view["types"]:
        fields = _Fields()
        if t["kind"] in ("record", "error"):
            for f in t["fields"]:
                fields.add(
                    FieldSpec(
                        f["name"],
                        f["name"],
                        _avro_text(f["type"]),
                        f["required"],
                        "",
                        _words(f["description"]),
                    )
                )
            section = fields.section("fields")
        elif t["kind"] == "enum":
            # Un symbole retiré ou ajouté change les valeurs permises : compté comme un champ
            # obligatoire, donc « différent ».
            for symbol in t["symbols"]:
                fields.add(FieldSpec(symbol, symbol, "symbol", True))
            section = fields.section("symbols")
        else:
            fields.add(FieldSpec("size", "size", str(t["size"]), True))
            section = fields.section("fields")
        out[t["fullname"]] = MethodSpec(
            t["fullname"], t["fullname"], (section,), _words(t["description"])
        )
    return out


# --- Entrée ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    """Les méthodes d'un fichier, ou pourquoi il ne se lit pas (`error`)."""

    methods: dict[str, MethodSpec] = field(default_factory=dict)
    error: str = ""


COMPARABLE_FORMATS = (FORMAT_OPENAPI, FORMAT_GRAPHQL, FORMAT_WSDL, FORMAT_AVRO)


def read_methods(fmt: str, filename: str, raw: bytes) -> Reading:
    """Les méthodes d'un fichier de contrat du format `fmt` (un de `COMPARABLE_FORMATS`)."""
    try:
        if fmt == FORMAT_OPENAPI:
            return Reading(openapi_methods(raw))
        if fmt == FORMAT_GRAPHQL:
            return Reading(graphql_methods(filename, raw))
        if fmt == FORMAT_WSDL:
            return Reading(wsdl_methods(raw))
        if fmt == FORMAT_AVRO:
            return Reading(avro_methods(filename, raw))
    except openapi.OpenApiError as exc:
        return Reading(error=str(exc) or "openapi")
    except ParserError as exc:
        return Reading(error=exc.detail or exc.code)
    return Reading(error="format")
