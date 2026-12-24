"""Extracteur dbt Cloud (ticket 8871061f) : transforme un nœud normalisé d'un
environnement (lu par `sources/dbt_cloud_env.py`) en schéma raw.

Comme pour l'extracteur d'org Salesforce, il n'y a pas de fichier original : l'« original »
d'un nœud est sa forme normalisée, sérialisée de façon déterministe (`node_to_source`),
clés et listes triées, sans horodatage ni état de run. Le socle de collecte calcule le
checksum sur cette forme : un nœud qui n'a pas changé n'est pas retransformé, et une
recollecte sans changement côté dbt ne réécrit aucun fichier. La clé de travail est
l'identifiant unique dbt du nœud (`model.shop.orders`).

Le schéma garde tout ce que dbt dit du nœud, sous des clés `x-dbt-*` ; ses colonnes sont
ses propriétés. `x-kind` vaut le type de nœud dbt (model, source, test…), ce qui range
les nœuds par type dans l'Explorateur raw.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ossie_studio.parsers.base import (
    CIBLE_RAW,
    ParsedObject,
    ParserError,
    PluginContext,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.sources.dbt_cloud_env import DbtColumn, DbtNode

EXTRACTOR_ID = "dbt-cloud"
ENGINE = "dbt-cloud"
# Version de l'extracteur : en changer force la retransformation de tous les nœuds.
EXTRACTOR_VERSION = "1.0"
_GLOBS = ["*"]
_KEY = re.compile(r"[^A-Za-z0-9._-]+")


def node_key(unique_id: str) -> str:
    """Clé (nom du fichier raw et `$id`) d'un nœud : son identifiant unique dbt, les
    caractères hors `[A-Za-z0-9._-]` remplacés par `-`."""
    return _KEY.sub("-", unique_id).strip("-") or "node"


def _column_payload(column: DbtColumn) -> dict[str, Any]:
    return {
        "name": column.name,
        "type": column.type,
        "description": column.description,
        "tags": list(column.tags),
        "lineage": list(column.lineage),
    }


def node_to_source(node: DbtNode) -> bytes:
    """L'original normalisé d'un nœud : JSON trié, une ligne de fin."""
    payload = {
        "resource_type": node.resource_type,
        "unique_id": node.unique_id,
        "name": node.name,
        "package": node.package,
        "path": node.path,
        "description": node.description,
        "tags": list(node.tags),
        "meta": dict(node.meta),
        "owner": node.owner,
        "group": node.group,
        "database": node.database,
        "schema": node.schema,
        "alias": node.alias,
        "materialization": node.materialization,
        "columns": None if node.columns is None else [_column_payload(c) for c in node.columns],
        "parents": list(node.parents),
        "children": list(node.children),
        "details": dict(node.details),
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return (text + "\n").encode("utf-8")


def node_from_source(raw: bytes | str) -> DbtNode:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("not_object")
    columns = data.get("columns")
    return DbtNode(
        resource_type=str(data["resource_type"]),
        unique_id=str(data["unique_id"]),
        name=str(data["name"]),
        package=str(data.get("package") or ""),
        path=str(data.get("path") or ""),
        description=str(data.get("description") or ""),
        tags=tuple(data.get("tags") or ()),
        meta=dict(data.get("meta") or {}),
        owner=str(data.get("owner") or ""),
        group=str(data.get("group") or ""),
        database=str(data.get("database") or ""),
        schema=str(data.get("schema") or ""),
        alias=str(data.get("alias") or ""),
        materialization=str(data.get("materialization") or ""),
        columns=None
        if columns is None
        else tuple(
            DbtColumn(
                name=str(c["name"]),
                type=str(c.get("type") or ""),
                description=str(c.get("description") or ""),
                tags=tuple(c.get("tags") or ()),
                lineage=tuple(c.get("lineage") or ()),
            )
            for c in columns
        ),
        parents=tuple(data.get("parents") or ()),
        children=tuple(data.get("children") or ()),
        details=dict(data.get("details") or {}),
    )


_OPTIONAL = (
    ("x-dbt-package", "package"),
    ("x-dbt-path", "path"),
    ("x-dbt-owner", "owner"),
    ("x-dbt-group", "group"),
    ("x-dbt-database", "database"),
    ("x-dbt-schema", "schema"),
    ("x-dbt-alias", "alias"),
    ("x-dbt-materialization", "materialization"),
)


def _column_fragment(column: DbtColumn) -> dict[str, Any]:
    fragment: dict[str, Any] = {}
    if column.description:
        fragment["description"] = column.description
    if column.type:
        fragment["x-dbt-type"] = column.type
    if column.tags:
        fragment["x-dbt-tags"] = list(column.tags)
    if column.lineage:
        fragment["x-dbt-lineage"] = list(column.lineage)
    return fragment


def build_schema(node: DbtNode) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "$id": schema_file(node_key(node.unique_id)),
        "title": node.name,
        "type": "object",
        "x-engine": ENGINE,
        "x-kind": node.resource_type,
        "x-dbt-unique-id": node.unique_id,
    }
    if node.description:
        schema["description"] = node.description
    for key, attribute in _OPTIONAL:
        value = getattr(node, attribute)
        if value:
            schema[key] = value
    if node.tags:
        schema["x-dbt-tags"] = list(node.tags)
    if node.meta:
        schema["x-dbt-meta"] = dict(node.meta)
    if node.parents:
        schema["x-dbt-parents"] = list(node.parents)
    if node.children:
        schema["x-dbt-children"] = list(node.children)
    if node.details:
        schema["x-dbt-details"] = dict(node.details)
    if node.columns is None:
        if node.materialization or node.database:
            # Le catalogue n'a pas les colonnes (`dbt docs generate` jamais lancé).
            schema["x-dbt-columns-unread"] = True
    elif node.columns:
        schema["properties"] = {c.name: _column_fragment(c) for c in node.columns}
    return schema


class DbtCloudExtractor:
    """Extracteur d'environnement dbt Cloud pour une collecte."""

    cible = CIBLE_RAW
    id = EXTRACTOR_ID
    label = "dbt Cloud"
    version = EXTRACTOR_VERSION

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        return schema_plugin_run(context, self)

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        objects: list[ParsedObject] = []
        for path, raw in sorted(files.items()):
            try:
                node = node_from_source(raw)
            except (ValueError, TypeError, KeyError) as exc:
                raise ParserError("unreadable", str(exc)) from exc
            objects.append(
                ParsedObject(
                    key=node_key(node.unique_id),
                    sources=[path],
                    schema=dump_schema(build_schema(node)),
                )
            )
        return objects
