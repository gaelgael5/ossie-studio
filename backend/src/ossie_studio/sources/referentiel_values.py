"""Vérifier les valeurs des propriétés liées à un référentiel (ticket docflow 4cbb5f50,
qui reprend le besoin de e6fc0715, epic « Référentiels »).

Gael, 24/11/2026 : « on verra si l'application respecte des données de référentiel ou
pas ». Décisions du 29/11/2026 :

- on vérifie les **valeurs déclarées dans raw** : l'énumération du code vers laquelle
  pointe la propriété (`$ref` vers un schéma qui porte `enum`, comme l'écrivent les
  parseurs C#, Java, TypeScript…), ou l'`enum` posé sur la propriété elle-même (type
  énuméré PostgreSQL, énumération OpenAPI). Pas de requête sur la base : le contrôle
  se refait de lui-même à chaque collecte ;
- dans **les deux sens** : valeurs déclarées absentes du référentiel (avertissement),
  valeurs du référentiel que l'application ne déclare jamais (information) ;
- montré dans la **Curation**, sur la propriété liée, et en **avertissement** dans la
  page de publication, jamais bloquant.

Une propriété est comparée aux valeurs de la propriété du référentiel à laquelle elle
est liée. Pour une clé composée, chaque propriété de la clé est comparée à sa
colonne : raw ne déclare pas de couples, on ne peut donc pas les vérifier ensemble.
La comparaison est exacte (casse comprise).
"""

from __future__ import annotations

import posixpath
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.repo import read_referentiel
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.paths import ASSETS_DIR, safe_source_path
from ossie_studio.sources.referentiel_links import LinkTarget, links_of, name_of

# Sous-schémas où chercher une énumération (nullable écrit en `anyOf`, tableau…).
_NESTED = ("anyOf", "oneOf", "allOf")


@dataclass(frozen=True)
class ValueCheck:
    """Résultat pour une propriété liée qui déclare ses valeurs."""

    referentiel: str
    property: str  # propriété du référentiel
    declared: list[str]
    missing: list[str] = field(default_factory=list)  # déclarées, absentes du référentiel
    unused: list[str] = field(default_factory=list)  # du référentiel, jamais déclarées


def _enum(node: Any) -> list[str] | None:
    if isinstance(node, dict) and isinstance(node.get("enum"), list):
        return [str(v) for v in node["enum"] if v is not None]
    return None


def declared_values(prop: dict[str, Any], resolve: Callable[[str], Any]) -> list[str] | None:
    """Les valeurs que raw déclare pour cette propriété, None s'il n'en déclare pas.
    `resolve` lit le schéma visé par un `$ref` (None s'il est introuvable)."""
    found = _enum(prop)
    if found is not None:
        return found
    ref = prop.get("$ref")
    if isinstance(ref, str) and ref and not ref.startswith("#"):
        found = _enum(resolve(ref.split("#", 1)[0]))
        if found is not None:
            return found
    items = prop.get("items")
    if isinstance(items, dict):
        found = declared_values(items, resolve)
        if found is not None:
            return found
    for key in _NESTED:
        for sub in prop.get(key) or []:
            if isinstance(sub, dict):
                found = declared_values(sub, resolve)
                if found is not None:
                    return found
    return None


def _resolver(root: Path, source: str) -> Callable[[str], Any]:
    """Lit un schéma cité par un asset : dans le raw de la source (l'énumération n'a
    pas besoin d'être retenue), sinon parmi ses assets. Jamais hors de la source."""
    try:
        base = safe_source_path(root, source)
    except ValueError:
        return lambda _ref: None

    def resolve(ref: str) -> Any:
        rel = posixpath.normpath(ref)
        if rel.startswith("..") or rel.startswith("/"):
            return None
        for folder in (RAW_DIR, ASSETS_DIR):
            file = base / folder / rel
            if file.is_file():
                try:
                    return load_schema(file.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, SchemaReadError):
                    return None
        return None

    return resolve


class ReferentielValues:
    """Les valeurs des propriétés des référentiels de la vue, lues une fois chacune."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._cache: dict[str, list[dict[str, Any]] | None] = {}

    def of(self, referentiel: str, prop: str) -> set[str] | None:
        if referentiel not in self._cache:
            try:
                self._cache[referentiel] = read_referentiel(self._root, referentiel).values
            except (ReferentielError, OSError, UnicodeDecodeError, ValueError):
                self._cache[referentiel] = None
        rows = self._cache[referentiel]
        if rows is None:
            return None
        return {str(r[prop]) for r in rows if isinstance(r, dict) and r.get(prop) is not None}


def value_checks(
    root: Path,
    source: str,
    asset: dict[str, Any],
    targets: Mapping[str, LinkTarget],
    values: ReferentielValues | None = None,
) -> dict[str, ValueCheck]:
    """Pour chaque propriété liée à un référentiel existant et dont raw déclare les
    valeurs : l'écart dans les deux sens (nom de la propriété → résultat)."""
    values = values or ReferentielValues(root)
    resolve = _resolver(root, source)
    props = asset.get("properties")
    props = props if isinstance(props, dict) else {}
    out: dict[str, ValueCheck] = {}
    for prop_name, link in sorted(links_of(asset).items()):
        referentiel = name_of(str(link.get("schema") or ""))
        prop = props.get(prop_name)
        if referentiel not in targets or not isinstance(prop, dict):
            continue  # lien cassé : déjà signalé comme tel
        declared = declared_values(prop, resolve)
        known = values.of(referentiel, str(link.get("property") or ""))
        if declared is None or known is None:
            continue
        out[prop_name] = ValueCheck(
            referentiel=referentiel,
            property=str(link.get("property") or ""),
            declared=declared,
            missing=[v for v in declared if v not in known],
            unused=sorted(known - set(declared)),
        )
    return out
