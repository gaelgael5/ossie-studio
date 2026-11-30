"""Usages des tags gouvernés sur les assets (ticket docflow db130ab5, reste de d79cf62d),
et certification d'un asset (ticket bee7bfb1, reste de 7f2cd9ef).

Un tag se pose sur un asset, au niveau de l'objet (`x-tags`, dans son `.extend.yaml`).
La gouvernance vit dans le dépôt de l'espace, par branche, comme les assets : les
usages se lisent donc dans la vue de la personne (branche + brouillon). Un tag est
comparé sans tenir compte de la casse (`Gouvernance/PII` compte pour `gouvernance/pii`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.governance.repo import Cert
from ossie_studio.governance.tags import normalize_tag_id
from ossie_studio.sources.curation_assets import read_assets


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
