"""Extracteur SQL : transforme un objet de catalogue normalisé (table, vue…) en
JSON Schema, selon les conventions. **Dialect-agnostique** : chaque moteur
(PostgreSQL, SQL Server, Snowflake) lit son catalogue et résout ses types en
fragments JSON Schema (il connaît ses types) ; cet extracteur assemble l'objet.

Il n'y a pas de fichier original : l'« original » d'un objet est sa définition
normalisée lue dans le catalogue, sérialisée de façon déterministe. Le socle de
collecte calcule le checksum sur cette forme — ajouter des **données** ne la
change pas, seule la **structure** compte.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from ossie_studio.databases.base import CatalogObject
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

if TYPE_CHECKING:
    from ossie_studio.sources.collect_core import TechManifest

_SLUG = re.compile(r"[^a-zA-Z0-9]+")
_GLOBS = ["*"]

# Libellés d'affichage par dialecte.
_LABELS = {"postgres": "PostgreSQL", "sqlserver": "SQL Server", "snowflake": "Snowflake"}
# Les extracteurs de catalogue SQL, par leur identifiant de parseur : les seuls dont la
# clé de travail est `schéma.objet` (`source_key`).
SQL_DIALECTS = frozenset(_LABELS)


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-").lower() or "objet"


def object_key(schema: str, name: str) -> str:
    """Clé (nom du fichier raw et `$id`) d'un objet d'une base : `schéma.objet`, chaque
    nom passé par `_slug`, le point qui les sépare gardé.

    Décision de Gael du 11/12/2026 (ticket 37a9e957) : `RAW.SALES_ORDERS` donne
    `raw.sales-orders` et `RAW_SALES.ORDERS` donne `raw-sales.orders`, deux objets
    distincts ; avant, le point devenait `-` et les deux se confondaient en
    `raw-sales-orders`. Deux noms que `_slug` confond encore (casse : `Order` et
    `order` ; ponctuation dans un même nom : `a-b` et `a_b`) restent une collision, en
    erreur `key_collision`, jamais départagée par un suffixe qui dépendrait de l'ordre
    de lecture."""
    return f"{_slug(schema)}.{_slug(name)}"


# Au-delà, un pointeur aux points innombrables n'est cherché que sous ses trois découpes
# les plus probables : 2^(n-1) - 1 découpes sinon.
_MAX_KEY_PARTS = 8


def table_keys(table: str) -> set[str]:
    """Les clés d'objet que peut désigner un pointeur `SCHÉMA.TABLE` (`x-references`,
    `x-depends-on`) ou `PROJET.SCHÉMA.TABLE` (projet SQL Server), sous la forme de
    `object_key` (ticket 37a9e957).

    Le pointeur joint les noms par des points, et un nom peut lui-même en contenir : sa
    découpe n'est pas connue. Toutes les découpes en au moins deux noms sont rendues
    (`a.b.c` : `a.b-c`, `a-b.c`, `a.b.c`) ; celle qui nomme un objet de la source est la
    bonne, et `SpaceObjects.by_table` refuse de choisir quand plusieurs en nomment un."""
    parts = table.split(".")
    if len(parts) < 2:
        return set()
    if len(parts) > _MAX_KEY_PARTS:
        cuts = [[1], [len(parts) - 1], list(range(1, len(parts)))]
    else:
        cuts = [
            [i for i in range(1, len(parts)) if mask >> (i - 1) & 1]
            for mask in range(1, 1 << (len(parts) - 1))
        ]
    keys: set[str] = set()
    for at in cuts:
        bounds = [0, *at, len(parts)]
        keys.add(".".join(_slug(".".join(parts[a:b])) for a, b in pairwise(bounds)))
    return keys


def source_key(obj: CatalogObject) -> str:
    """Clé d'un objet dans la table de travail : `schéma.objet`."""
    return f"{obj.schema}.{obj.name}"


def catalog_sources(objects: Iterable[CatalogObject]) -> dict[str, bytes]:
    """Les fichiers d'origine d'une collecte de base, un par clé de travail (`source_key`).

    Décision de Gael du 11/12/2026 (ticket a27e55ed) : `schéma.objet` n'est pas injective
    dès qu'un schéma ou un nom contient un point (table `c` du schéma `a.b`, table `b.c`
    du schéma `a` : `a.b.c` toutes les deux). Avant, la seconde écrasait la première en
    silence avant même l'extracteur. Le fichier d'une clé disputée porte maintenant tous
    ses objets, et l'extracteur le refuse en `key_collision` en les nommant : aucun n'est
    écrit, l'objet raw déjà collecté sous cette clé reste tel quel, comme pour une
    collision de clé raw (ticket 37a9e957). La forme de la clé de travail ne change pas :
    elle se voit dans la table de travail et le compte rendu (question laissée à Gael)."""
    groups: dict[str, list[CatalogObject]] = {}
    for obj in objects:
        groups.setdefault(source_key(obj), []).append(obj)
    return {
        key: object_to_source(same[0]) if len(same) == 1 else _collision_source(same)
        for key, same in groups.items()
    }


def _collision_source(objects: list[CatalogObject]) -> bytes:
    """L'original d'une clé de travail disputée : les objets qui la partagent, dans un
    ordre qui ne dépend pas de la lecture du catalogue (checksum stable)."""
    named = sorted((o.schema, o.name, o.kind) for o in objects)
    mapping = {"collision": [{"schema": s, "name": n, "kind": k} for s, n, k in named]}
    return (json.dumps(mapping, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def sql_schemas(
    entries: Iterable[tuple[str, str, Iterable[str]]], titles: Mapping[str, str]
) -> dict[str, str]:
    """Fichier raw → nom du schéma SQL de l'objet, tel que le catalogue le donne, pour
    les objets collectés dans une base (règle de tri « Schéma SQL », ticket ad8e0181).

    `entries` : les entrées des manifestes techniques de la source (clé de travail,
    parseur, destinations) ; `titles` : le titre de chaque schéma raw, qui est le nom de
    l'objet. Un fichier absent du résultat n'a pas de schéma SQL connu.

    La clé de travail est `schéma.objet` : la couper sur un point serait faux dès qu'un
    des deux noms en contient un. Le nom de l'objet étant connu, on le retire de la fin
    de la clé : ce qui reste est le schéma, exactement. Tout ce qui ne se lit pas ainsi
    (parseur d'une source Git, titre qui ne termine pas la clé, deux schémas possibles
    pour un même fichier) est laissé sans schéma plutôt que deviné."""
    found: dict[str, set[str]] = {}
    for source, parser, destinations in entries:
        if parser not in SQL_DIALECTS:
            continue
        for dest in destinations:
            suffix = f".{titles.get(dest) or ''}"
            if len(suffix) > 1 and source.endswith(suffix) and len(source) > len(suffix):
                found.setdefault(dest, set()).add(source[: -len(suffix)])
    return {dest: next(iter(names)) for dest, names in found.items() if len(names) == 1}


def object_to_source(obj: CatalogObject) -> bytes:
    """Sérialise un objet de catalogue en JSON **déterministe** : c'est l'original
    sur lequel le socle calcule le checksum (structure seulement)."""
    mapping: dict[str, Any] = {
        "schema": obj.schema,
        "name": obj.name,
        "kind": obj.kind,
        "description": obj.description,
        "columns": [
            {
                "name": c.name,
                "schema": c.schema,
                "required": c.required,
                "position": c.position,
                "default": c.default,
                "description": c.description,
            }
            for c in obj.columns
        ],
        "primary_key": list(obj.primary_key),
        "unique_keys": [list(k) for k in obj.unique_keys],
        "foreign_keys": [
            {
                "columns": list(fk.columns),
                "ref_schema": fk.ref_schema,
                "ref_object": fk.ref_object,
                "ref_columns": list(fk.ref_columns),
                "enforced": fk.enforced,
            }
            for fk in obj.foreign_keys
        ],
        "depends_on": list(obj.depends_on),
        "extra": dict(obj.extra),
    }
    return (json.dumps(mapping, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _references_by_column(foreign_keys: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    refs: dict[str, list[dict[str, Any]]] = {}
    for fk in foreign_keys:
        ref_schema = fk.get("ref_schema", "")
        ref_object = fk.get("ref_object", "")
        ref_columns = fk.get("ref_columns") or []
        for i, local in enumerate(fk.get("columns") or []):
            ref_col = ref_columns[i] if i < len(ref_columns) else ""
            entry: dict[str, Any] = {"table": f"{ref_schema}.{ref_object}", "column": ref_col}
            if fk.get("enforced") is False:
                entry["enforced"] = False
            refs.setdefault(local, []).append(entry)
    return refs


def _build_schema(data: dict[str, Any]) -> dict[str, Any]:
    key = object_key(data["schema"], data["name"])
    schema: dict[str, Any] = {
        "$id": schema_file(key),
        "title": data["name"],
        "x-kind": data["kind"],
    }
    if data.get("description"):
        schema["description"] = data["description"]
    for extra_key, extra_value in (data.get("extra") or {}).items():
        schema[extra_key] = extra_value

    schema["type"] = "object"
    refs = _references_by_column(data.get("foreign_keys") or [])
    properties: dict[str, Any] = {}
    required: list[str] = []
    for column in data.get("columns") or []:
        name = column["name"]
        fragment = dict(column.get("schema") or {})
        fragment["x-position"] = column["position"]
        if column.get("description"):
            fragment["description"] = column["description"]
        if column.get("default") is not None:
            fragment["x-default"] = column["default"]
        if name in refs:
            found = refs[name]
            fragment["x-references"] = found[0] if len(found) == 1 else found
        properties[name] = fragment
        if column.get("required"):
            required.append(name)
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = sorted(required)
    if data.get("primary_key"):
        schema["x-primary-key"] = list(data["primary_key"])
    if data.get("unique_keys"):
        schema["x-unique-keys"] = [list(k) for k in data["unique_keys"]]
    if data.get("depends_on"):
        schema["x-depends-on"] = list(data["depends_on"])
    return schema


def build_object_schema(data: dict[str, Any]) -> dict[str, Any]:
    """Construit le JSON Schema d'un objet normalisé (table/vue). Partagé avec le
    parseur de projet SQL Server, qui enrichit `extra` et les fragments de
    colonnes (x-engine, x-source, contentSchema, x-derived-from…)."""
    return _build_schema(data)


class SqlExtractor:
    """Extracteur de catalogue SQL pour un dialecte. Ne lit jamais les données :
    il transforme des objets normalisés déjà lus en JSON Schema."""

    cible = CIBLE_RAW
    # 1.1 : clé `schéma.objet` qui garde le point (ticket 37a9e957, décision de Gael du
    # 11/12/2026). Toutes les sources base sont relues à la collecte suivante : chaque
    # objet change de fichier raw, l'ancien part.
    version = "1.1"

    def __init__(self, dialect: str) -> None:
        self.id = dialect
        self.label = _LABELS.get(dialect, dialect)

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        present = set(context.contents)

        def stale(previous: TechManifest) -> set[str]:
            # Version changée (clé `schéma.objet` du ticket 37a9e957) : tout est relu, et
            # les entrées d'avant doivent rester pour que leurs anciens fichiers partent.
            # Rendues ici, elles seraient oubliées avec leur fichier fondu
            # (`raw-sales-orders`), que plus rien ne retirerait.
            if previous.parsers.get(self.id) != self.version:
                return set()
            # Seulement les objets encore au catalogue : une entrée donnée ici n'est plus
            # tenue pour disparue, et le fichier raw d'un objet disparu ne partirait jamais.
            return _sharing_a_file(previous) & present

        return schema_plugin_run(context, self, stale=stale)

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        objects: list[ParsedObject] = []
        for path, raw in sorted(files.items()):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ParserError("unreadable", str(exc)) from exc
            if "collision" in data:
                # Ticket a27e55ed : plusieurs objets du catalogue pour une même clé de
                # travail (`catalog_sources`), nommés un par un.
                from ossie_studio.sources.collect_core import KEY_COLLISION

                named = ", ".join(f"{o['name']} (schéma {o['schema']})" for o in data["collision"])
                raise ParserError(KEY_COLLISION, f"{path}: {named}")
            schema = _build_schema(data)
            objects.append(
                ParsedObject(
                    key=object_key(data["schema"], data["name"]),
                    sources=[path],
                    schema=dump_schema(schema),
                )
            )
        return objects


def _sharing_a_file(previous: TechManifest) -> set[str]:
    """Les objets du catalogue qui, à la collecte précédente, visaient le même fichier
    raw qu'un autre.

    Un objet du catalogue donne un fichier raw et un seul : deux entrées pour un même
    fichier sont deux objets de même clé, fondus en silence par une collecte d'avant le
    ticket 37a9e957 (le dernier écrit a écrasé l'autre). Inchangés, ils ne seraient
    jamais relus et la collision jamais dite : ils sont relus, pour qu'elle le soit dès
    la collecte suivante. Incrémenter la version de l'extracteur l'aurait fait aussi,
    en relisant tous les objets de toutes les sources base pour rien."""
    by_dest: dict[str, set[str]] = {}
    for source, entry in previous.entries.items():
        for dest in entry.destinations:
            by_dest.setdefault(dest, set()).add(source)
    return {source for same in by_dest.values() if len(same) > 1 for source in same}


def sql_extractor(dialect: str) -> SqlExtractor:
    return SqlExtractor(dialect)
