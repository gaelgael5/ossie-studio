"""Règles de tri d'une source : écarter en masse le bruit (schémas `STAGING`,
classes `*Dto`, champs techniques `ETL_LOAD_TS`…).

Les règles **ne suppriment rien** : `raw/` reste complet. Elles filtrent
l'affichage de la curation et de la revue. Elles vivent dans le manifeste de la
source (section `tri`) ; ce module ne fait que les valider et les évaluer — pur,
sans accès disque.
"""

from __future__ import annotations

import fnmatch
import functools
from dataclasses import dataclass
from typing import Any

import re2  # type: ignore[import-untyped]

from ossie_studio.parsers.conventions import schema_key

# Ce sur quoi porte une règle. Les quatre premières écartent un **objet** entier ;
# `field-name` écarte un **champ** d'un objet.
TRI_TARGETS = ("object-name", "object-type", "field-name", "file-path", "sql-schema")
TRI_KINDS = ("glob", "regex")
_RULE_KEYS = {"target", "pattern", "kind", "label"}
# Où la cible `sql-schema` lit le nom du schéma SQL d'un objet. Cette clé n'est PAS
# écrite dans le schéma raw : le lecteur la pose sur le schéma réduit qu'il donne aux
# règles (`with_sql_schema`), d'après le manifeste technique de la collecte, qui garde
# la clé `schéma.objet` de chaque objet d'une base (`sql_extract.sql_schemas`). Le `$id`
# ne peut pas servir (ticket ad8e0181) : il garde bien le point depuis le ticket 37a9e957
# (`raw.sales-orders`), mais chaque nom y est passé par `_slug` (casse et ponctuation
# perdues : `RAW_SALES` y devient `raw-sales`) et un nom peut lui-même contenir un
# point. Le manifeste garde le nom exact du catalogue.
SQL_SCHEMA_KEY = "x-sql-schema"
# Un projet SQL Server (source Git) n'a pas de manifeste de base : son parseur écrit le
# schéma SQL de chaque table et vue dans son schéma raw, tel que le projet l'écrit
# (ticket 2d89ce07, décision de Gael du 11/12/2026). Pour une base, `SQL_SCHEMA_KEY`
# reste la seule lue (le format raw des bases ne change pas).
DB_SCHEMA_KEY = "x-db-schema"

# Ticket 7d4d4efa, d'après la décision de Gael du 9 décembre 2026 pour les motifs de la
# gouvernance (ticket a25d5ee4) : un motif `regex` passe par RE2, en temps linéaire. Avec
# `re`, un seul motif comme `(.|\w)+_dto` bloquait la curation et l'Explorateur des
# minutes. Ce que RE2 ne sait pas compiler (référence arrière, regard avant ou arrière,
# groupe atomique…) est refusé à la validation (`pattern_invalid`) et ne correspond
# jamais ; `\w`, `\d`, `\s`, `\b` ne lisent que l'ASCII (`\pL` pour une lettre
# accentuée). Entre dans la version des index de l'Explorateur (`explorer_service`) :
# changer de moteur change ce que les règles écartent, les index se recalculent.
TRI_PATTERN_ENGINE = "re2"


@dataclass(frozen=True)
class TriRule:
    target: str
    pattern: str
    kind: str  # glob | regex
    label: str = ""  # libellé libre (affichage), optionnel


def validate_tri_rules(raw: Any) -> list[str]:
    """Liste des erreurs d'une section `triage` (vide = valide). Chaque erreur
    **nomme la règle** par son index, pour un refus lisible."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        return ["triage_invalid"]
    errors: list[str] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"triage[{i}]:invalid")
            continue
        if set(item) - _RULE_KEYS:
            errors.append(f"triage[{i}]:unknown_key")
        if item.get("target") not in TRI_TARGETS:
            errors.append(f"triage[{i}]:target_invalid")
        pattern = item.get("pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            errors.append(f"triage[{i}]:pattern_required")
        kind = item.get("kind")
        if kind not in TRI_KINDS:
            errors.append(f"triage[{i}]:kind_invalid")
        elif kind == "regex" and isinstance(pattern, str) and _regex(pattern, False) is None:
            errors.append(f"triage[{i}]:pattern_invalid")
        if "label" in item and not isinstance(item["label"], str):
            errors.append(f"triage[{i}]:label_invalid")
    return errors


def compile_rules(raw: Any) -> list[TriRule]:
    """Construit les règles depuis la section brute du manifeste. Ignore en silence
    une entrée mal formée (le manifeste est validé en amont ; c'est une défense en
    profondeur côté lecture)."""
    out: list[TriRule] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        target = item.get("target")
        pattern = item.get("pattern")
        kind = item.get("kind")
        if target not in TRI_TARGETS or kind not in TRI_KINDS:
            continue
        if not isinstance(pattern, str) or not pattern.strip():
            continue
        label = item.get("label") if isinstance(item.get("label"), str) else ""
        out.append(TriRule(target=target, pattern=pattern, kind=kind, label=label or ""))
    return out


def rule_label(rule: TriRule) -> str:
    """Libellé affichable d'une règle (celui saisi, ou un résumé déterministe)."""
    return rule.label or f"{rule.target} {rule.kind}: {rule.pattern}"


@functools.lru_cache(maxsize=1024)
def _regex(pattern: str, fold: bool) -> Any | None:
    """Le motif compilé par RE2 (sans la casse si `fold`), ou None s'il est refusé."""
    options = re2.Options()
    # Un motif refusé est un refus nommé, pas une ligne sur la sortie d'erreur du serveur.
    options.log_errors = False
    options.case_sensitive = not fold
    try:
        return re2.compile(pattern, options)
    except re2.error:
        return None


def _matches(rule: TriRule, value: str) -> bool:
    if not value:
        return False
    # Un schéma SQL se compare sans tenir compte de la casse, à la différence des autres
    # cibles (ticket ad8e0181) : un nom sans guillemets est rendu en majuscules par
    # Snowflake et en minuscules par PostgreSQL, et la personne qui écrit `staging` n'a
    # pas à savoir ce que fait son moteur. Deux schémas qui ne diffèrent que par la
    # casse sont écartés ensemble : sans gravité, une règle ne supprime rien.
    fold = rule.target == "sql-schema"
    if rule.kind == "regex":
        rx = _regex(rule.pattern, fold)
        # Recherche n'importe où dans le texte, comme `re.search` avant RE2.
        return rx is not None and rx.search(value) is not None
    if fold:
        return fnmatch.fnmatchcase(value.lower(), rule.pattern.lower())
    return fnmatch.fnmatchcase(value, rule.pattern)


def _strip_json(name: str) -> str:
    return schema_key(name)


def _source_files(schema: dict[str, Any]) -> list[str]:
    """Chaînes feuilles sous `x-source` (chemins de fichiers d'origine)."""
    out: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            out.append(value)
        elif isinstance(value, dict):
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    walk(schema.get("x-source"))
    return out


def with_sql_schema(schema: dict[str, Any], sql_schema: str) -> dict[str, Any]:
    """Le schéma donné aux règles, avec le nom de son schéma SQL s'il est connu. Rend
    une copie : le schéma réduit vient des faits gardés en base, partagés entre les
    lectures."""
    return {**schema, SQL_SCHEMA_KEY: sql_schema} if sql_schema else schema


def _sql_schema_of(schema: dict[str, Any]) -> str:
    """Nom du schéma SQL d'un objet, tel que le catalogue ou le projet SQL Server le
    donne ; "" quand il n'est pas connu (autre objet d'une source Git, projet collecté
    avant que son parseur n'écrive `x-db-schema`, asset dont le brut a disparu) : la
    règle ne s'y applique alors pas, plutôt que de deviner un nom dans le `$id`."""
    return str(schema.get(SQL_SCHEMA_KEY) or schema.get(DB_SCHEMA_KEY) or "")


def _object_values(schema: dict[str, Any], target: str) -> list[str]:
    if target == "object-name":
        return [str(schema.get("title") or _strip_json(str(schema.get("$id") or "")) or "")]
    if target == "object-type":
        return [str(schema.get("x-kind") or "")]
    if target == "file-path":
        return _source_files(schema)
    if target == "sql-schema":
        return [_sql_schema_of(schema)]
    return []


def object_excluded(schema: dict[str, Any], rules: list[TriRule]) -> TriRule | None:
    """Première règle d'objet qui écarte ce schéma, ou None. `field-name` ne porte
    pas sur l'objet entier."""
    for rule in rules:
        if rule.target == "field-name":
            continue
        for value in _object_values(schema, rule.target):
            if _matches(rule, value):
                return rule
    return None


def field_excluded(name: str, rules: list[TriRule]) -> TriRule | None:
    """Première règle de champ qui écarte ce champ, ou None."""
    for rule in rules:
        if rule.target == "field-name" and _matches(rule, name):
            return rule
    return None
