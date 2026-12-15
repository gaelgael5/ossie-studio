"""Contrat OpenAPI **complet** à côté de son découpage (ticket docflow e79d008f).

Gael, 24/11/2026 : « le parseur raw a tout découpé. C'est bien mais il faut
également pouvoir voir le contrat complet. Tu vas le recopier dans le
répertoire sous un nom spécifique contrat.full.openapi.yaml ; le nom est en dur
pour comprendre dans l'affichage que c'est un répertoire qui expose un contrat
OAS. »

Ce module sait :
- tenir les copies (`raw/contracts/<dossier>/contrat.full.openapi.yaml`, le
  dossier étant celui où l'explorateur range les schémas du contrat) et leur
  index (`raw/contracts-index.yaml`) que l'explorateur lit — mécanique commune
  aux formats depuis le ticket c6725ef9, dans `contract_copies` ;
- tirer d'un contrat une **vue lisible** (opérations, ce qu'on donne, ce qu'on
  reçoit) que l'écran met en mots simples.

La copie est **intégrale et telle quelle** (JSON compris : un JSON est un YAML
valide) : c'est le contrat imposé par le tiers, on ne le reformate pas.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from ossie_studio.parsers.base import OutputAction
from ossie_studio.parsers.contract_copies import (
    CONTRACTS_DIR,
    CONTRACTS_INDEX_VERSION,
    OPENAPI_COPIES,
    ContractEntry,
    ContractFacts,
    contract_copy_actions,
    contract_folder,
    copy_names,
    dump_contracts_index,
    parse_contracts_index,
)
from ossie_studio.parsers.enum_members import enum_member, enum_members_of

# Réexportés : la mécanique des copies est commune aux formats (contract_copies).
__all__ = [
    "CONTRACTS_DIR",
    "CONTRACTS_INDEX",
    "CONTRACTS_INDEX_VERSION",
    "FULL_CONTRACT_NAME",
    "ContractEntry",
    "contract_folder",
    "copy_names",
    "dump_contracts_index",
    "full_contract_actions",
    "parse_contracts_index",
    "readable_contract",
]

FULL_CONTRACT_NAME = OPENAPI_COPIES.name
CONTRACTS_INDEX = OPENAPI_COPIES.index

_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "options", "head", "trace")
_SCHEMA_REF_PREFIX = "#/components/schemas/"
# Garde contre les `$ref` circulaires des composants (paramètre → paramètre…).
_MAX_REF_DEPTH = 8
# Choix d'une énumération montrés dans le panneau des propriétés : tous, sauf une
# énumération démesurée (un code généré peut en porter des milliers).
_MAX_CHOICES = 500


def _map(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def is_full_contract(path: str) -> bool:
    return PurePosixPath(path).name.endswith(FULL_CONTRACT_NAME)


def operation_count(doc: dict[str, Any]) -> int:
    paths = doc.get("paths")
    if not isinstance(paths, dict):
        return 0
    return sum(
        1
        for item in paths.values()
        if isinstance(item, dict)
        for m in _HTTP_METHODS
        if isinstance(item.get(m), dict)
    )


def full_contract_actions(
    contracts: dict[str, tuple[bytes, dict[str, Any]]],
    previous_index: str | None,
) -> tuple[list[OutputAction], list[str]]:
    """Écritures et suppressions (relatives à `raw/`) des copies intégrales des
    contrats OpenAPI **valides** (chemin → contenu, document chargé) ; voir
    `contract_copies.contract_copy_actions`."""
    facts = {
        source: (
            raw,
            ContractFacts(
                title=str(_map(doc.get("info")).get("title", "")),
                version=str(_map(doc.get("info")).get("version", "")),
                operations=operation_count(doc),
            ),
        )
        for source, (raw, doc) in contracts.items()
    }
    return contract_copy_actions(facts, previous_index, kind=OPENAPI_COPIES)


# --- Vue lisible --------------------------------------------------------------


def _resolve(doc: dict[str, Any], node: Any, depth: int = 0) -> Any:
    """Suit un `$ref` interne vers un composant **autre qu'un schéma**
    (paramètre, corps, réponse partagés) : l'écran montre ce qu'il contient. Les
    schémas, eux, restent des noms (ce sont les objets découpés)."""
    while (
        isinstance(node, dict)
        and isinstance(node.get("$ref"), str)
        and not node["$ref"].startswith(_SCHEMA_REF_PREFIX)
        and depth < _MAX_REF_DEPTH
    ):
        ref = node["$ref"]
        if not ref.startswith("#/"):
            return {}
        target: Any = doc
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            target = target.get(part) if isinstance(target, dict) else None
        node = target if isinstance(target, dict) else {}
        depth += 1
    return node


def describe_schema(node: Any, schema_files: dict[str, str], depth: int = 0) -> dict[str, Any]:
    """Ce que transporte un schéma, en une forme que l'écran met en mots :
    `ref` (un objet du contrat, avec son fichier découpé), `list` (une liste de…),
    `object` (un objet sans nom, ses champs), `type` (texte, nombre…)."""
    if not isinstance(node, dict) or depth > 3:
        return {"kind": "type", "type": ""}
    ref = node.get("$ref")
    if isinstance(ref, str):
        if ref.startswith(_SCHEMA_REF_PREFIX):
            name = ref[len(_SCHEMA_REF_PREFIX) :]
            return {"kind": "ref", "name": name, "file": schema_files.get(name, "")}
        return {"kind": "type", "type": ""}
    for combo in ("oneOf", "anyOf", "allOf"):
        options = node.get(combo)
        if isinstance(options, list) and options:
            described = [describe_schema(o, schema_files, depth + 1) for o in options[:6]]
            # Un membre qui n'apporte aucun type (souvent `allOf: [$ref, {description}]`,
            # la façon d'ajouter une description à une référence) ne se lit pas :
            # « un mélange de Depot et n'importe quoi » devient « l'objet Depot ».
            meaningful = [
                d for d in described if d != {"kind": "type", "type": "", "format": "", "enum": []}
            ]
            if len(meaningful) == 1:
                return meaningful[0]
            return {"kind": combo, "options": meaningful or described}
    node_type = node.get("type")
    if isinstance(node_type, list):
        node_type = next((t for t in node_type if t != "null"), "")
    if node_type == "array" or "items" in node:
        return {"kind": "list", "of": describe_schema(node.get("items"), schema_files, depth + 1)}
    props = node.get("properties")
    if node_type == "object" or isinstance(props, dict):
        return {
            "kind": "object",
            "fields": sorted(props)[:30] if isinstance(props, dict) else [],
        }
    return {
        "kind": "type",
        "type": str(node_type or ""),
        "format": str(node.get("format") or ""),
        "enum": [str(v) for v in node.get("enum") or []][:12],
    }


def _content_schema(doc: dict[str, Any], content: Any, files: dict[str, str]) -> dict[str, Any]:
    """Premier type de contenu (JSON de préférence) et ce qu'il transporte."""
    if not isinstance(content, dict) or not content:
        return {}
    media = next((m for m in content if "json" in m), next(iter(content)))
    body = content.get(media)
    schema = body.get("schema") if isinstance(body, dict) else None
    return {"media": media, "schema": describe_schema(schema, files) if schema else None}


def _parameters(doc: dict[str, Any], *groups: Any) -> list[dict[str, Any]]:
    """Paramètres du chemin puis de l'opération ; celui de l'opération remplace
    celui du chemin de même nom et même emplacement (règle OpenAPI)."""
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for group in groups:
        for raw in group if isinstance(group, list) else []:
            param = _resolve(doc, raw)
            if not isinstance(param, dict) or not param.get("name"):
                continue
            key = (str(param.get("name")), str(param.get("in", "")))
            seen[key] = param
    return [
        {
            "name": name,
            "in": where,
            "required": bool(p.get("required")) or where == "path",
            "description": str(p.get("description") or ""),
            "schema": describe_schema(p.get("schema"), {}) if p.get("schema") else None,
        }
        for (name, where), p in seen.items()
    ]


_SHAPE_KEYS = ("type", "properties", "allOf", "anyOf", "oneOf", "items", "$ref", "enum")


def _is_described_ref(value: dict[str, Any]) -> bool:
    """`allOf: [$ref, {description: …}]` : une référence à laquelle on ajoute une
    description, pas un objet décrit sur place (« l'objet Depot »)."""
    members = [_map(m) for m in value.get("allOf") or []]
    shaped = [m for m in members if any(k in m for k in _SHAPE_KEYS)]
    return (
        len(shaped) == 1 and "$ref" in shaped[0] and not isinstance(value.get("properties"), dict)
    )


def _is_inline_object(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and "$ref" not in value
        and (isinstance(value.get("properties"), dict) or "allOf" in value)
        and not _is_described_ref(value)
    )


def _is_array(value: Any) -> bool:
    return isinstance(value, dict) and (value.get("type") == "array" or "items" in value)


def _nestable(value: Any) -> bool:
    """Objet décrit sur place, ou liste (à toute profondeur) d'objets décrits sur place."""
    if _is_inline_object(value):
        return True
    return _is_array(value) and _nestable(_map(value).get("items"))


_MAX_NEST = 10


def _nest(
    value: Any,
    key: str,
    title: str,
    registry: dict[str, dict[str, Any]],
    schemas: dict[str, Any],
    files: dict[str, str],
    depth: int,
) -> dict[str, Any]:
    """Enregistre un objet ou une liste décrits SUR PLACE dans une propriété
    (ticket 21566af3) et rend la référence qui le remplace dans la propriété.
    Gael : « l'objet parent est un array, il faut pouvoir le visualiser, et
    dedans mettre un composant item puisque c'est là qu'il est décrit ». Une
    liste devient un nœud `list` (nom de la propriété) qui contient `item`."""
    node = _map(value)
    if _is_inline_object(node):
        registry[key] = {
            **_object_detail(schemas, key, files, node, registry, depth + 1),
            "inline": "object",
            "title": title,
        }
        return {"kind": "ref", "name": key, "file": ""}
    items = _map(node.get("items"))
    item_ref = _nest(items, f"{key}/item", "item", registry, schemas, files, depth + 1)
    registry[key] = {
        "name": key,
        "file": "",
        "description": str(node.get("description") or ""),
        "shape": {"kind": "list", "of": item_ref},
        "extends": [],
        "properties": [
            {
                "name": "item",
                "required": True,
                "description": str(items.get("description") or ""),
                "schema": {"kind": "list", "of": item_ref},
            }
        ],
        "inline": "list",
        "title": title,
    }
    return {"kind": "ref", "name": key, "file": ""}


def _object_detail(
    schemas: dict[str, Any],
    name: str,
    files: dict[str, str],
    node: dict[str, Any] | None = None,
    registry: dict[str, dict[str, Any]] | None = None,
    depth: int = 0,
) -> dict[str, Any]:
    """Un objet de `components/schemas` pour le panneau des propriétés (ticket
    82686dc0) : description, propriétés (type en forme `describe_schema`,
    obligatoire, description, valeurs possibles) et objets dont il hérite.
    `allOf` : les membres nommés deviennent « hérite de », leurs propriétés et
    celles des membres en ligne sont reprises (on montre tout ce que l'objet a).
    `node` : schéma en ligne (corps ou réponse d'une action, ticket c62f94e9),
    à la place de `components/schemas/<name>`.
    `registry` : reçoit les objets et listes décrits sur place dans les
    propriétés (ticket 21566af3), sous des clés « ~parent/propriété » qui ne
    peuvent pas être des noms de `components/schemas`."""
    node = _map(schemas.get(name)) if node is None else node
    extends: list[str] = []
    props: dict[str, Any] = {}
    required: set[str] = set()
    seen: set[str] = {name}

    def gather(current: dict[str, Any], depth: int = 0) -> None:
        if depth > 6:
            return
        for member in current.get("allOf") or []:
            member = _map(member)
            ref = member.get("$ref")
            if isinstance(ref, str) and ref.startswith(_SCHEMA_REF_PREFIX):
                parent = ref[len(_SCHEMA_REF_PREFIX) :]
                if parent not in extends:
                    extends.append(parent)
                if parent not in seen:
                    seen.add(parent)
                    gather(_map(schemas.get(parent)), depth + 1)
            else:
                gather(member, depth + 1)
        for key, value in _map(current.get("properties")).items():
            props.setdefault(str(key), value)
        required.update(str(r) for r in current.get("required") or [])

    gather(node)
    base = name if name.startswith("~") else f"~{name}"

    def prop_schema(key: str, value: Any) -> dict[str, Any]:
        if registry is not None and depth < _MAX_NEST and _nestable(value):
            return _nest(value, f"{base}/{key}", key, registry, schemas, files, depth)
        return describe_schema(value, files)

    detail: dict[str, Any] = {
        "name": name,
        "file": files.get(name, ""),
        "description": str(node.get("description") or ""),
        # Un objet composé (`allOf`) se lit comme un objet : ses propriétés sont réunies.
        "shape": (
            {"kind": "object", "fields": sorted(props)[:30]}
            if "allOf" in node
            else describe_schema(node, files)
        ),
        "extends": extends,
        "properties": [
            {
                "name": key,
                "required": key in required,
                "description": str(_map(value).get("description") or ""),
                "schema": prop_schema(key, value),
            }
            for key, value in props.items()
        ],
    }
    # Une énumération (ticket 407d6b87) : ses choix, que l'écran liste et qui la
    # distinguent d'un objet sans propriété.
    choices = _choices(node)
    if choices:
        detail["choices"] = choices
    return detail


def _choices(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Les choix d'une énumération, tous (la forme `describe_schema` s'arrête à douze) :
    les membres collectés dans le code (`x-enum-members` : nom, valeur écrite,
    description) quand ils couvrent la liste, sinon les valeurs de `enum`. Vide : ce
    n'est pas une énumération."""
    values = node.get("enum")
    if not isinstance(values, list) or not values:
        return []
    members = enum_members_of(node)
    if len(members) == len(values):
        return members[:_MAX_CHOICES]
    return [enum_member(str(v)) for v in values[:_MAX_CHOICES]]


def _inline_object(doc: dict[str, Any], content: Any) -> tuple[dict[str, Any], str] | None:
    """Schéma d'objet décrit EN LIGNE dans un corps ou une réponse (pas une
    référence nommée), et sa cardinalité : « 1 », ou « n » pour une liste
    d'objets en ligne. Ticket c62f94e9 : sur un contrat réel, le corps est un
    objet en ligne `{transactions: [Transaction]}` — sans ce repli le graphe de
    l'action n'avait rien à gauche et ses propriétés n'étaient pas consultables."""
    content = _map(content)
    if not content:
        return None
    media = next((m for m in content if "json" in m), next(iter(content)))
    schema = _resolve(doc, _map(content.get(media)).get("schema"))
    card = "1"
    if isinstance(schema, dict) and (schema.get("type") == "array" or "items" in schema):
        schema, card = _map(schema.get("items")), "n"
    if not isinstance(schema, dict) or "$ref" in schema:
        return None
    if isinstance(schema.get("properties"), dict) or "allOf" in schema:
        return schema, card
    return None


def _route_attribute(op: dict[str, Any]) -> dict[str, Any]:
    """L'attribut de route maison d'une opération d'un contrat reconstruit depuis le
    code (ticket 59235e4e), pour la pastille de l'écran ; rien pour un autre contrat,
    pour que la forme des opérations des contrats déposés ne change pas."""
    name = op.get("x-ossie-route-attribute")
    if not isinstance(name, str) or not name:
        return {}
    description = op.get("x-ossie-route-attribute-description")
    return {
        "route_attribute": {
            "name": name,
            "description": description if isinstance(description, str) else "",
            "inferred": op.get("x-ossie-route-inferred") is True,
        }
    }


def readable_contract(doc: dict[str, Any], schema_files: dict[str, str]) -> dict[str, Any]:
    """Vue lisible d'un contrat : présentation, adresses, une entrée par
    opération (ce qu'on donne, ce qu'on reçoit) et les objets qu'il décrit.
    `schema_files` : nom d'objet de `components/schemas` → fichier découpé dans
    `raw/` (pour ouvrir l'objet depuis la vue)."""
    info = _map(doc.get("info"))
    servers = [
        str(s.get("url")) for s in doc.get("servers") or [] if isinstance(s, dict) and s.get("url")
    ]
    operations: list[dict[str, Any]] = []
    components = _map(doc.get("components"))
    schemas = _map(components.get("schemas"))
    # Corps et réponses en ligne, consultables comme les objets nommés ; clés
    # préfixées « ~ » (jamais un nom de `components/schemas`).
    inline: dict[str, dict[str, Any]] = {}

    def register(key: str, content: Any, extra: dict[str, str]) -> dict[str, str] | None:
        found = _inline_object(doc, content)
        if found is None:
            return None
        node, card = found
        inline[key] = {**_object_detail(schemas, key, schema_files, node, inline), **extra}
        return {"key": key, "card": card}

    paths = _map(doc.get("paths"))
    for path, raw_item in paths.items():
        item = _resolve(doc, raw_item)
        if not isinstance(item, dict):
            continue
        for method in _HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            body = _resolve(doc, op.get("requestBody"))
            responses = _map(op.get("responses"))
            index = len(operations)
            operations.append(
                {
                    **_route_attribute(op),
                    "method": method.upper(),
                    "path": str(path),
                    "summary": str(op.get("summary") or ""),
                    "description": str(op.get("description") or ""),
                    "operation_id": str(op.get("operationId") or ""),
                    "tags": [str(t) for t in op.get("tags") or []],
                    "deprecated": bool(op.get("deprecated")),
                    "parameters": _parameters(doc, item.get("parameters"), op.get("parameters")),
                    "body": (
                        {
                            "required": bool(body.get("required")),
                            "description": str(body.get("description") or ""),
                            **_content_schema(doc, body.get("content"), schema_files),
                            "inline": register(
                                f"~body:{index}", body.get("content"), {"inline": "body"}
                            ),
                        }
                        if isinstance(body, dict) and body
                        else None
                    ),
                    "responses": [
                        {
                            "code": str(code),
                            "description": str(resp.get("description") or ""),
                            **_content_schema(doc, resp.get("content"), schema_files),
                            "inline": register(
                                f"~resp:{index}:{code}",
                                resp.get("content"),
                                {"inline": "response", "code": str(code)},
                            ),
                        }
                        for code, raw_resp in sorted(responses.items(), key=lambda kv: str(kv[0]))
                        for resp in [_resolve(doc, raw_resp)]
                        if isinstance(resp, dict)
                    ],
                }
            )
    return {
        "openapi": str(doc.get("openapi", "")),
        "title": str(info.get("title", "")),
        "version": str(info.get("version", "")),
        "description": str(info.get("description") or ""),
        "servers": servers,
        "operations": operations,
        "objects": [{"name": n, "file": schema_files.get(n, "")} for n in sorted(schemas)],
        # Détail de chaque objet, pour le graphe d'une méthode et le panneau des
        # propriétés (ticket 82686dc0) : tout vient du contrat, en un appel.
        "schemas": {
            **{n: _object_detail(schemas, n, schema_files, None, inline) for n in sorted(schemas)},
            **inline,
        },
    }
