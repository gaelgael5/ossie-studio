"""Tags gouvernés d'un contrat (epic 7eb448d6 « Contrats — tags gouvernés et
propriétaire », ticket c4377242). Gael, 04/12/2026 : « dans les contrats je voudrais
pouvoir gérer des tags ».

Décisions :
- **tags gouvernés seulement** : un tag posé existe dans le vocabulaire de la
  Gouvernance de la vue (`governance/repo.read_tags`) ; pas d'étiquette libre ;
- un tag retiré du vocabulaire depuis est **signalé, pas supprimé** (règle de l'espace
  Contrats) ;
- les tags que les règles posent sur le fichier raw d'une version « depuis raw »
  s'affichent **en lecture**, à part : ce sont ceux des objets que la collecte a tirés de
  ce fichier (même source, `origin` égal au chemin de la version).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ossie_studio.contrats.format import Contract, ContractError
from ossie_studio.governance.repo import read_tags
from ossie_studio.governance.tags import is_valid_tag_id, normalize_tag_id
from ossie_studio.sources.explorer import SourceEntries


def vocabulary(root: Path) -> list[str]:
    """Les tags du vocabulaire de la Gouvernance, dans la vue, triés."""
    return sorted(normalize_tag_id(t.id) for t in read_tags(root))


def resolve_tags(root: Path, wanted: Iterable[str]) -> tuple[str, ...]:
    """Les tags à ranger : normalisés, sans doublon, dans l'ordre saisi. Lève
    ContractError `contract_tag_invalid` ou `contract_tag_unknown` (valeur citée)."""
    known = set(vocabulary(root))
    kept: list[str] = []
    for value in wanted:
        tag = normalize_tag_id(value)
        if not is_valid_tag_id(tag):
            raise ContractError("contract_tag_invalid", value.strip())
        if tag not in known:
            raise ContractError("contract_tag_unknown", tag)
        if tag not in kept:
            kept.append(tag)
    return tuple(kept)


def tags_payload(root: Path, contract: Contract) -> list[dict[str, Any]]:
    """Les tags posés, chacun avec `known` : faux s'il a quitté le vocabulaire."""
    known = set(vocabulary(root))
    return [{"tag": tag, "known": normalize_tag_id(tag) in known} for tag in contract.tags]


def inherited_tags(contract: Contract, sources: dict[str, SourceEntries]) -> list[dict[str, Any]]:
    """Les tags posés par règle sur les objets tirés du fichier raw de chaque version
    « depuis raw », avec les versions d'où vient chacun ; triés par tag."""
    found: dict[str, list[str]] = {}
    for version in contract.versions:
        entries = sources.get(version.source) if not version.deposited else None
        if entries is None:
            continue
        for obj in entries.objects:
            if obj.origin != version.path:
                continue
            for tag in obj.tags:
                names = found.setdefault(tag.tag, [])
                if version.name not in names:
                    names.append(version.name)
    return [{"tag": tag, "versions": found[tag]} for tag in sorted(found)]
