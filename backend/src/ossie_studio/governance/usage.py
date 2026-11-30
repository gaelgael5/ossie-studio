"""Usages des tags gouvernés sur les assets (ticket docflow db130ab5, reste de d79cf62d).

Un tag se pose sur un asset, au niveau de l'objet (`x-tags`, dans son `.extend.yaml`).
La gouvernance vit dans le dépôt de l'espace, par branche, comme les assets : les
usages se lisent donc dans la vue de la personne (branche + brouillon). Un tag est
comparé sans tenir compte de la casse (`Gouvernance/PII` compte pour `gouvernance/pii`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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
