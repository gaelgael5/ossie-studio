"""Usages des tags gouvernés sur les assets (ticket docflow db130ab5, reste de d79cf62d),
certification d'un asset (ticket bee7bfb1, reste de 7f2cd9ef), et usages des niveaux
de classification avec leur réécriture au renommage (ticket 71b8151e, reste de
e9759db9).

Un tag se pose sur un asset, au niveau de l'objet (`x-tags`, dans son `.extend.yaml`).
La gouvernance vit dans le dépôt de l'espace, par branche, comme les assets : les
usages se lisent donc dans la vue de la personne (branche + brouillon). Un tag est
comparé sans tenir compte de la casse (`Gouvernance/PII` compte pour `gouvernance/pii`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.governance.classification_resolve import CLASSIFICATION_KEY
from ossie_studio.governance.repo import Cert
from ossie_studio.governance.tags import normalize_tag_id
from ossie_studio.sources.asset_files import write_asset
from ossie_studio.sources.curation_assets import read_assets
from ossie_studio.sources.paths import safe_assets_path


@dataclass(frozen=True)
class TaggedAsset:
    """Un asset qui porte un tag, et tous ses tags (normalisés)."""

    source: str
    path: str
    title: str
    tags: list[str] = field(default_factory=list)


def asset_tags(asset: dict[str, Any]) -> list[str]:
    """Les tags posés sur l'objet de l'asset, normalisés, sans doublon."""
    raw = asset.get("x-tags")
    values = raw if isinstance(raw, list) else []
    return list(dict.fromkeys(normalize_tag_id(str(v)) for v in values if str(v).strip()))


def tag_usages(root: Path) -> dict[str, list[TaggedAsset]]:
    """Tag normalisé → assets de la vue qui le portent (triés par source, chemin)."""
    out: dict[str, list[TaggedAsset]] = {}
    for (source, path), asset in sorted(read_assets(root).items()):
        tags = asset_tags(asset)
        if not tags:
            continue
        title = str(asset.get("title") or asset.get("$id") or path)
        tagged = TaggedAsset(source, path, title, tags)
        for tag in tags:
            out.setdefault(tag, []).append(tagged)
    return out


# --- Certification d'un asset (ticket bee7bfb1) -------------------------------------------


@dataclass(frozen=True)
class AssetCertification:
    """Le niveau de certification d'un asset : celui de plus bas rang parmi les tags
    de certification qu'il porte ; `conflict` s'il en porte plusieurs (fichier
    modifié à la main)."""

    id: str
    name: str
    rank: int
    icon: str
    tag: str
    conflict: bool = False


def certification_tags(certs: list[Cert]) -> set[str]:
    return {normalize_tag_id(c.tag) for c in certs if c.tag}


def certification_of(asset: dict[str, Any], certs: list[Cert]) -> AssetCertification | None:
    tags = set(asset_tags(asset))
    found = sorted(
        (c for c in certs if c.tag and normalize_tag_id(c.tag) in tags), key=lambda c: c.rank
    )
    if not found:
        return None
    best = found[0]
    return AssetCertification(
        best.id, best.name, best.rank, best.icon, best.tag, conflict=len(found) > 1
    )


# --- Niveaux de classification (ticket 71b8151e) ----------------------------------------


@dataclass
class LevelUsage:
    """Déclarations d'un niveau dans la vue : sur l'objet d'un asset, sur un champ."""

    assets: int = 0
    fields: int = 0

    def add(self, on_field: bool) -> None:
        if on_field:
            self.fields += 1
        else:
            self.assets += 1


def _declared(node: Any) -> dict[str, list[str]]:
    """{schéma : noms de niveaux} déclarés sur un nœud (nom ou liste selon le schéma)."""
    raw = node.get(CLASSIFICATION_KEY) if isinstance(node, dict) else None
    out: dict[str, list[str]] = {}
    for scheme, value in raw.items() if isinstance(raw, dict) else []:
        names = value if isinstance(value, list) else [value]
        out[str(scheme)] = [str(n) for n in names if isinstance(n, str) and n]
    return out


def _fields(asset: dict[str, Any]) -> list[dict[str, Any]]:
    props = asset.get("properties")
    return [p for p in (props.values() if isinstance(props, dict) else []) if isinstance(p, dict)]


@dataclass
class ClassificationUsages:
    """Par niveau : (schéma, nom) → usages. Par schéma : un asset ou un champ compte
    une fois, quel que soit le nombre de ses valeurs (schéma multi-valeurs)."""

    levels: dict[tuple[str, str], LevelUsage]
    schemes: dict[str, LevelUsage]


def classification_usages(root: Path) -> ClassificationUsages:
    """Déclarations de classification des assets de la vue (objet et champs)."""
    out = ClassificationUsages({}, {})

    def count(node: dict[str, Any], on_field: bool) -> None:
        for scheme, names in _declared(node).items():
            if names:
                out.schemes.setdefault(scheme, LevelUsage()).add(on_field)
            for name in names:
                out.levels.setdefault((scheme, name), LevelUsage()).add(on_field)

    for asset in read_assets(root).values():
        count(asset, on_field=False)
        for prop in _fields(asset):
            count(prop, on_field=True)
    return out


def classification_users(root: Path, scheme: str, name: str | None = None) -> list[str]:
    """Assets de la vue (« source/chemin », triés) qui déclarent une valeur du schéma
    `scheme` — ou seulement la valeur `name` — sur l'objet ou sur un champ. Sert au
    refus de supprimer un niveau ou un schéma encore utilisé (ticket 3f9c7583)."""
    out: list[str] = []
    for (source, path), asset in sorted(read_assets(root).items()):
        nodes = [asset, *_fields(asset)]
        if any(_declares(node, scheme, name) for node in nodes):
            out.append(f"{source}/{path}")
    return out


def _declares(node: dict[str, Any], scheme: str, name: str | None) -> bool:
    names = _declared(node).get(scheme, [])
    return bool(names) if name is None else name in names


def _rename_in(node: dict[str, Any], scheme: str, old: str, new: str) -> bool:
    raw = node.get(CLASSIFICATION_KEY)
    if not isinstance(raw, dict) or scheme not in raw:
        return False
    value = raw[scheme]
    if isinstance(value, list) and old in value:
        raw[scheme] = [new if v == old else v for v in value]
        return True
    if value == old:
        raw[scheme] = new
        return True
    return False


def rename_level(root: Path, scheme: str, old: str, new: str) -> int:
    """Réécrit la valeur `old` du schéma en `new` dans les assets de la vue (objet et
    champs), dans le même enregistrement que le niveau. Rend le nombre d'assets
    réécrits."""
    if old == new:
        return 0
    changed = 0
    for (source, path), asset in read_assets(root).items():
        touched = _rename_in(asset, scheme, old, new)
        for prop in _fields(asset):
            touched = _rename_in(prop, scheme, old, new) or touched
        if touched:
            write_asset(safe_assets_path(root, source) / path, asset)
            changed += 1
    return changed
