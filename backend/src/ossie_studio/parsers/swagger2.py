"""Conversion d'un contrat Swagger 2.0 en OpenAPI 3.0 (ticket docflow 88b24cc4).

Gael, 05/12/2026 : « il faut être capable de le lire puis de le convertir. » L'espace
Contrats ne lit qu'OpenAPI 3.x (lecture facile, opérations, schémas) : un Swagger 2.0 reçu
(par URL ou déposé) est converti ici, puis entre comme les autres versions ; le fichier
reçu est gardé à côté (`contrats/format.py`).

Aucune bibliothèque du projet ne fait cette conversion, et les paquets Python qui la font
sont peu ou plus maintenus : conversion **bornée** écrite ici, sur ce que l'espace
Contrats lit (chemins, opérations, corps, réponses, schémas, sécurité). Ce qui n'a pas
d'équivalent OpenAPI 3 est gardé en extension `x-…` plutôt que perdu.
"""

from __future__ import annotations

import json
from typing import Any

import yaml

from ossie_studio.parsers.openapi import OpenApiError, load_yaml

TARGET_VERSION = "3.0.3"
# Une structure plus profonde n'est pas un contrat écrit à la main : c'est une boucle
# d'ancres YAML (alias vers un ancêtre) — erreur rendue, jamais de débordement de pile.
MAX_DEPTH = 64
_HTTP_METHODS = ("get", "put", "post", "delete", "patch", "options", "head")
_FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")
_DEFAULT_MEDIA = ["application/json"]
_REF_PREFIXES = {
    "#/definitions/": "#/components/schemas/",
    "#/parameters/": "#/components/parameters/",
    "#/responses/": "#/components/responses/",
}
# Ce qui, dans un paramètre Swagger 2.0, décrit la valeur : en OpenAPI 3 cela passe dans
# `schema`.
_VALUE_KEYS = (
    "type", "format", "items", "default", "maximum", "exclusiveMaximum", "minimum",
    "exclusiveMinimum", "maxLength", "minLength", "pattern", "maxItems", "minItems",
    "uniqueItems", "enum", "multipleOf",
)  # fmt: skip
_COLLECTION_STYLES = {
    "csv": ("form", False),
    "multi": ("form", True),
    "ssv": ("spaceDelimited", False),
    "pipes": ("pipeDelimited", False),
}
_OAUTH_FLOWS = {
    "implicit": ("implicit", ("authorizationUrl",)),
    "password": ("password", ("tokenUrl",)),
    "application": ("clientCredentials", ("tokenUrl",)),
    "accessCode": ("authorizationCode", ("authorizationUrl", "tokenUrl")),
}


def is_swagger2(doc: Any) -> bool:
    return isinstance(doc, dict) and str(doc.get("swagger", "")).startswith("2.")


def convert_file(filename: str, raw: bytes) -> bytes:
    """Le contrat OpenAPI 3 d'un fichier Swagger 2.0, écrit dans la même forme que reçue
    (JSON reste JSON, YAML reste YAML : l'extension rangée ne change pas). Lève
    OpenApiError : `yaml_invalid`, `not_openapi`, `ref_missing`, `swagger_unconvertible`."""
    try:
        # Le lecteur rapide des contrats (ticket cec00d29), qui refuse aussi les ancres
        # imbriquées avant la conversion, qui déplie le document (ticket 6b54d76f) :
        # `_check_depth` ne voit que la profondeur, pas le nombre de nœuds.
        doc = load_yaml(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise OpenApiError("yaml_invalid") from exc
    except OpenApiError as exc:
        if exc.code != "yaml_alias_recursive":
            raise
        # Une ancre récursive était déjà refusée ici sous ce nom : refus gardé tel quel.
        raise OpenApiError("swagger_unconvertible", "profondeur") from None
    converted = convert(doc)
    if filename.lower().endswith(".json"):
        return (json.dumps(converted, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return yaml.safe_dump(converted, sort_keys=False, allow_unicode=True).encode("utf-8")


def convert(doc: Any) -> dict[str, Any]:
    """Le document OpenAPI 3.0 d'un document Swagger 2.0 chargé."""
    if not is_swagger2(doc):
        raise OpenApiError("not_openapi")
    _check_depth(doc, 0)
    _check_definition_refs(doc)
    return _Converter(doc).document()


def _check_depth(node: Any, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise OpenApiError("swagger_unconvertible", "profondeur")
    children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
    for child in children:
        _check_depth(child, depth + 1)


def _iter_refs(node: Any) -> list[str]:
    if isinstance(node, dict):
        own = [node["$ref"]] if isinstance(node.get("$ref"), str) else []
        return own + [r for v in node.values() for r in _iter_refs(v)]
    if isinstance(node, list):
        return [r for v in node for r in _iter_refs(v)]
    return []


def _check_definition_refs(doc: dict[str, Any]) -> None:
    """Une référence interne vers une définition absente rend le contrat inconvertible
    (même refus que pour un OpenAPI 3 : `ref_missing`)."""
    for prefix in _REF_PREFIXES:
        section = doc.get(prefix[2:-1])
        names = section if isinstance(section, dict) else {}
        for ref in _iter_refs(doc):
            if ref.startswith(prefix) and ref[len(prefix) :] not in names:
                raise OpenApiError("ref_missing", ref)


def _ref(ref: str) -> str:
    for old, new in _REF_PREFIXES.items():
        if ref.startswith(old):
            return new + ref[len(old) :]
    return ref  # externe (autre fichier, URL) : laissée telle quelle, comme en 3.x


def schema(node: Any) -> Any:
    """Un schéma Swagger 2.0 en schéma OpenAPI 3.0 : références réécrites, `x-nullable`
    → `nullable`, `type: file` → chaîne binaire, `discriminator` nommé → objet."""
    if isinstance(node, list):
        return [schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "$ref" and isinstance(value, str):
            out[key] = _ref(value)
        elif key == "x-nullable" and isinstance(value, bool):
            out["nullable"] = value
        elif key == "type" and value == "file":
            out.update(type="string", format="binary")
        elif key == "discriminator" and isinstance(value, str):
            out[key] = {"propertyName": value}
        else:
            out[key] = schema(value)
    return out


def _extensions(node: dict[str, Any], *keys: str) -> dict[str, Any]:
    """Les clés reprises telles quelles : celles nommées et toutes les extensions `x-`."""
    return {k: v for k, v in node.items() if k in keys or k.startswith("x-")}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class _Converter:
    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc
        self.parameters = _dict(doc.get("parameters"))
        self.consumes = _list(doc.get("consumes")) or _DEFAULT_MEDIA
        self.produces = _list(doc.get("produces")) or _DEFAULT_MEDIA

    def document(self) -> dict[str, Any]:
        doc = self.doc
        out: dict[str, Any] = {"openapi": TARGET_VERSION}
        out.update(_extensions(doc, "info", "tags", "externalDocs", "security"))
        servers = self._servers()
        if servers:
            out["servers"] = servers
        out["paths"] = {p: self._path_item(_dict(i)) for p, i in _dict(doc.get("paths")).items()}
        components = self._components()
        if components:
            out["components"] = components
        return out

    def _servers(self) -> list[dict[str, str]]:
        """`host` + `basePath` + `schemes` → `servers`. Sans schéma déclaré, https (le
        schéma par défaut de Swagger 2.0 est celui qui a servi le document, inconnu ici)."""
        host, base = self.doc.get("host"), str(self.doc.get("basePath") or "")
        if not isinstance(host, str) or not host:
            return [{"url": base}] if base else []
        schemes = [s for s in _list(self.doc.get("schemes")) if isinstance(s, str)] or ["https"]
        return [{"url": f"{scheme}://{host}{base}"} for scheme in schemes]

    def _components(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        schemas = _dict(self.doc.get("definitions"))
        if schemas:
            out["schemas"] = {name: schema(s) for name, s in schemas.items()}
        params = {n: self._parameter(_dict(p)) for n, p in self.parameters.items()
                  if _dict(p).get("in") not in ("body", "formData")}  # fmt: skip
        if params:
            out["parameters"] = params
        responses = _dict(self.doc.get("responses"))
        if responses:
            out["responses"] = {c: self._response(_dict(r), self.produces)
                                for c, r in responses.items()}  # fmt: skip
        security = _dict(self.doc.get("securityDefinitions"))
        if security:
            out["securitySchemes"] = {n: _security(_dict(s)) for n, s in security.items()}
        return out

    def _resolved(self, param: Any) -> dict[str, Any]:
        """Un paramètre, sa référence globale résolue quand il est un corps ou un
        formulaire : ceux-là deviennent un `requestBody`, qui n'a pas de référence
        commune avec un paramètre en OpenAPI 3."""
        node = _dict(param)
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/parameters/"):
            target = _dict(self.parameters.get(ref[len("#/parameters/") :]))
            if target.get("in") in ("body", "formData"):
                return target
        return node

    def _path_item(self, item: dict[str, Any]) -> dict[str, Any]:
        out = _extensions(item, "summary", "description")
        shared = [self._resolved(p) for p in _list(item.get("parameters"))]
        plain = [self._parameter(p) for p in shared if p.get("in") not in ("body", "formData")]
        if plain:
            out["parameters"] = plain
        for method in _HTTP_METHODS:
            op = item.get(method)
            if isinstance(op, dict):
                out[method] = self._operation(op, shared)
        return out

    def _operation(self, op: dict[str, Any], shared: list[dict[str, Any]]) -> dict[str, Any]:
        out = _extensions(op, "tags", "summary", "description", "externalDocs", "operationId",
                          "deprecated", "security")  # fmt: skip
        own = [self._resolved(p) for p in _list(op.get("parameters"))]
        # Les paramètres simples du chemin restent au niveau du chemin (même règle en 3.0) ;
        # un corps ou un formulaire du chemin, lui, doit descendre dans le `requestBody`
        # de chaque opération — sauf si l'opération redéclare le même nom au même lieu.
        keys = {(p.get("name"), p.get("in")) for p in own}
        params = [p for p in shared if (p.get("name"), p.get("in")) not in keys] + own
        plain = [self._parameter(p) for p in own if p.get("in") not in ("body", "formData")]
        if plain:
            out["parameters"] = plain
        consumes = _list(op.get("consumes")) or self.consumes
        body = _request_body(params, consumes)
        if body is not None:
            out["requestBody"] = body
        produces = _list(op.get("produces")) or self.produces
        out["responses"] = {str(c): self._response(_dict(r), produces)
                            for c, r in _dict(op.get("responses")).items()}  # fmt: skip
        return out

    def _parameter(self, param: dict[str, Any]) -> dict[str, Any]:
        if isinstance(param.get("$ref"), str):
            return {"$ref": _ref(param["$ref"])}
        out = _extensions(param, "name", "in", "description", "required", "allowEmptyValue")
        out["schema"] = schema({k: param[k] for k in _VALUE_KEYS if k in param})
        fmt = param.get("collectionFormat")
        if isinstance(fmt, str) and param.get("type") == "array":
            if fmt in _COLLECTION_STYLES and (param.get("in") == "query" or fmt == "csv"):
                style, explode = _COLLECTION_STYLES[fmt]
                out.update(style=style if param.get("in") == "query" else "simple",
                           explode=explode)  # fmt: skip
            elif fmt != "csv":
                out["x-collectionFormat"] = fmt  # tsv, ou multi hors requête : sans équivalent
        return out

    def _response(self, resp: dict[str, Any], produces: list[Any]) -> dict[str, Any]:
        if isinstance(resp.get("$ref"), str):
            return {"$ref": _ref(resp["$ref"])}
        out = _extensions(resp)
        out["description"] = str(resp.get("description") or "")
        headers = _dict(resp.get("headers"))
        if headers:
            out["headers"] = {n: _header(_dict(h)) for n, h in headers.items()}
        examples = _dict(resp.get("examples"))
        if "schema" in resp:
            body = schema(resp["schema"])
            out["content"] = {
                str(m): {"schema": body, **({"example": examples[m]} if m in examples else {})}
                for m in produces
            }
        return out


def _header(header: dict[str, Any]) -> dict[str, Any]:
    out = _extensions(header, "description")
    out["schema"] = schema({k: header[k] for k in _VALUE_KEYS if k in header})
    return out


def _request_body(params: list[dict[str, Any]], consumes: list[Any]) -> dict[str, Any] | None:
    """`in: body` → `requestBody` pour chaque type de `consumes` ; `in: formData` → un
    objet dont chaque champ est une propriété, sous les types de formulaire."""
    body = [p for p in params if p.get("in") == "body"]
    form = [p for p in params if p.get("in") == "formData"]
    if body and form:
        # Interdit par Swagger 2.0 lui-même : aucun corps OpenAPI 3 ne dit les deux.
        raise OpenApiError("swagger_unconvertible", "body et formData dans une même opération")
    if body:
        param = body[0]
        out = _extensions(param, "description")
        content = schema(param.get("schema", {}))
        out["content"] = {str(m): {"schema": content} for m in consumes}
        if param.get("required"):
            out["required"] = True
        return out
    if not form:
        return None
    properties: dict[str, Any] = {}
    for p in form:
        prop = schema({k: p[k] for k in _VALUE_KEYS if k in p})
        if p.get("description"):
            prop["description"] = p["description"]
        properties[str(p.get("name", ""))] = prop
    required = [str(p.get("name", "")) for p in form if p.get("required")]
    object_schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        object_schema["required"] = required
    media = [m for m in consumes if m in _FORM_TYPES]
    if not media:
        has_file = any(p.get("type") == "file" for p in form)
        media = ["multipart/form-data" if has_file else "application/x-www-form-urlencoded"]
    out = {"content": {str(m): {"schema": object_schema} for m in media}}
    if required:
        out["required"] = True
    return out


def _security(scheme: dict[str, Any]) -> dict[str, Any]:
    kind = scheme.get("type")
    out = _extensions(scheme, "description")
    if kind == "basic":
        return {**out, "type": "http", "scheme": "basic"}
    if kind == "apiKey":
        return {**out, "type": "apiKey", "name": scheme.get("name", ""), "in": scheme.get("in", "")}
    if kind == "oauth2" and scheme.get("flow") in _OAUTH_FLOWS:
        flow_name, urls = _OAUTH_FLOWS[str(scheme["flow"])]
        flow: dict[str, Any] = {u: scheme.get(u, "") for u in urls}
        flow["scopes"] = _dict(scheme.get("scopes"))
        return {**out, "type": "oauth2", "flows": {flow_name: flow}}
    raise OpenApiError("swagger_unconvertible", f"securityDefinitions : type {kind}")
