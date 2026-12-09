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

Raw vit en base (ticket 8e38a05e) : l'énumération citée est lue par un `RawReader`
(contenus chargés en base par l'appelant, `cited_paths` dit lesquels), plus dans
`raw/` de la vue ; les assets, eux, restent lus dans la vue.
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
from ossie_studio.sources.paths import plain_asset_file, safe_source_path
from ossie_studio.sources.referentiel_links import LinkTarget, links_of, name_of
from ossie_studio.tree_guard import LinkedPathError

# Sous-schémas où chercher une énumération (nullable écrit en `anyOf`, tableau…).
_NESTED = ("anyOf", "oneOf", "allOf")

# Un fichier raw d'une source, lu en base : (source, chemin relatif à `raw/`) → contenu,
# None s'il n'existe pas.
RawReader = Callable[[str, str], str | None]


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


def _within(ref: str) -> str | None:
    """Le chemin cité, relatif au dossier de la source ; None s'il en sort."""
    rel = posixpath.normpath(ref)
    return None if rel.startswith("..") or rel.startswith("/") else rel


def _resolver(root: Path, source: str, raw: RawReader | None) -> Callable[[str], Any]:
    """Lit un schéma cité par un asset : dans le raw de la source, en base
    (l'énumération n'a pas besoin d'être retenue), sinon parmi ses assets. Jamais hors
    de la source."""
    try:
        safe_source_path(root, source)
    except ValueError:
        return lambda _ref: None
    except LinkedPathError:
        # Dossier de la source lié (ticket 2d2b77d2) : le raw, lu en base, reste lisible ;
        # aucun asset ne l'est (`plain_asset_file` ci-dessous rend None).
        pass

    def resolve(ref: str) -> Any:
        rel = _within(ref)
        if rel is None:
            return None
        text = raw(source, rel) if raw is not None else None
        try:
            if text is not None:
                return load_schema(text)
            # Ticket aa40657e (règle de `tree_guard`) : un asset atteint à travers un lien
            # symbolique compte comme absent ; `is_file()` le suivait.
            file = plain_asset_file(root, source, rel)
            if file is not None:
                return load_schema(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SchemaReadError):
            return None
        return None

    return resolve


def _linked(
    asset: dict[str, Any], targets: Mapping[str, LinkTarget]
) -> list[tuple[str, str, dict[str, Any], dict[str, Any]]]:
    """(propriété, référentiel, lien, nœud) des propriétés liées à un référentiel
    existant (un lien cassé est signalé comme tel, pas vérifié)."""
    props = asset.get("properties")
    props = props if isinstance(props, dict) else {}
    out = []
    for prop_name, link in sorted(links_of(asset).items()):
        referentiel = name_of(str(link.get("schema") or ""))
        prop = props.get(prop_name)
        if referentiel in targets and isinstance(prop, dict):
            out.append((prop_name, referentiel, link, prop))
    return out


def cited_paths(asset: dict[str, Any], targets: Mapping[str, LinkTarget]) -> set[str]:
    """Les fichiers de la source que `value_checks` peut lire pour cet asset (cibles des
    `$ref` de ses propriétés liées, relatives à `raw/`) : ceux à charger en base avant."""
    out: set[str] = set()

    def record(ref: str) -> None:
        rel = _within(ref)
        if rel is not None:
            out.add(rel)

    for _name, _referentiel, _link, prop in _linked(asset, targets):
        declared_values(prop, record)
    return out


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
    raw: RawReader | None = None,
) -> dict[str, ValueCheck]:
    """Pour chaque propriété liée à un référentiel existant et dont raw déclare les
    valeurs : l'écart dans les deux sens (nom de la propriété → résultat). `raw` lit
    les énumérations citées dans le raw en base (`cited_paths`) ; sans lui, seules
    celles des assets sont lues."""
    values = values or ReferentielValues(root)
    resolve = _resolver(root, source, raw)
    out: dict[str, ValueCheck] = {}
    for prop_name, referentiel, link, prop in _linked(asset, targets):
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
