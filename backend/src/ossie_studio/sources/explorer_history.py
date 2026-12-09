"""Explorateur raw : historique lisible d'un schéma (vue exclusive) et changements
de la dernière collecte (onglet « Changements », ticket e9016242).

Chaque commit qui a touché le fichier schéma — ou, raw vivant en base, la version
de la collecte d'avant — est comparé à la version suivante, et la différence est
dite en clair : champ ajouté, retiré, type changé (« type de Total : decimal →
Money »), obligation changée, description changée. Un commit qui ne change rien de
lisible (réordonnancement…) est omis. Les changements sont des codes stables,
traduits par l'interface.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.parsers.conventions import (
    SchemaReadError,
    load_schema,
    required_names,
    schema_key,
)


def _load(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    try:
        data = load_schema(text)
    except SchemaReadError:
        return {}
    return data if isinstance(data, dict) else {}


def type_text(prop: dict[str, Any]) -> str:
    """Type d'un champ en une courte chaîne, sans résoudre les références (un
    historique compare des versions, pas l'espace d'aujourd'hui)."""
    if "$ref" in prop:
        return schema_key(str(prop["$ref"]).rsplit("/", 1)[-1])
    if "x-unresolved-type" in prop:
        return str(prop["x-unresolved-type"])
    items, extra = prop.get("items"), prop.get("additionalProperties")
    if prop.get("type") == "array" and isinstance(items, dict):
        return f"{type_text(items)}[]"
    if prop.get("type") == "object" and isinstance(extra, dict):
        return f"map<{type_text(extra)}>"
    kind = prop.get("type")
    text = "/".join(map(str, kind)) if isinstance(kind, list) else str(kind or "any")
    return f"{text} ({prop['format']})" if prop.get("format") else text


def _props(schema: dict[str, Any]) -> dict[str, Any]:
    value = schema.get("properties")
    return value if isinstance(value, dict) else {}


def schema_changes(before_text: str | None, after_text: str | None) -> list[dict[str, Any]]:
    before, after = _load(before_text), _load(after_text)
    if before is None and after is None:
        return []
    if before is None:
        return [{"code": "created"}]
    if after is None:
        return [{"code": "deleted"}]
    changes: list[dict[str, Any]] = []
    if (before.get("description") or "") != (after.get("description") or ""):
        changes.append({"code": "description_changed"})
    old_props = _props(before)
    new_props = _props(after)
    # `required` mal formé (raw d'avant le refus du validateur, ticket 4bda1580) : lu
    # comme « aucun champ requis » plutôt que de faire lever l'historique.
    old_req, new_req = required_names(before), required_names(after)
    for name in new_props:
        if name not in old_props:
            changes.append({"code": "field_added", "field": name})
    for name in old_props:
        if name not in new_props:
            changes.append({"code": "field_removed", "field": name})
    for name, prop in new_props.items():
        old = old_props.get(name)
        if not isinstance(old, dict) or not isinstance(prop, dict):
            continue
        if type_text(old) != type_text(prop):
            changes.append(
                {
                    "code": "field_type",
                    "field": name,
                    "before": type_text(old),
                    "after": type_text(prop),
                }
            )
        if (name in old_req) != (name in new_req):
            changes.append({"code": "field_required", "field": name, "required": name in new_req})
        if (old.get("description") or "") != (prop.get("description") or ""):
            changes.append({"code": "field_description", "field": name})
    return changes


def collection_changes(previous_text: str | None, current_text: str) -> list[dict[str, Any]]:
    """Onglet « Changements » (epic « Raw hors du dépôt de travail », ticket e9016242) :
    ce que la dernière collecte a changé dans un schéma, par rapport à sa version de la
    collecte d'avant (`previous_text` None : objet nouveau). Pour un objet nouveau, tout
    est ajout : « schéma créé » puis chacun de ses champs ; inchangé, aucune ligne."""
    if previous_text is None:
        current = _load(current_text) or {}
        return [{"code": "created"}] + [
            {"code": "field_added", "field": name} for name in _props(current)
        ]
    return schema_changes(previous_text, current_text)
