"""Le vocabulaire et le contrôle des tags gouvernés de la cartographie, partagés par les
objets (`object_tags`, ticket 77a27410) et les diagrammes (`diagram_tags`, ticket ee5256c9).

À part d'`object_tags` : ce module ne dépend que de la Gouvernance, si bien que l'écriture
d'un diagramme par l'agent (`mcp_surface/document_type_stores`) peut s'en servir sans
importer les verrous d'objet, qui importent eux-mêmes les imports et l'agent (cycle).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.governance.repo import read_tags
from ossie_studio.governance.tags import is_valid_tag_id, normalize_tag_id


def file_vocabulary(root: Path) -> list[str]:
    """Les tags du vocabulaire de la Gouvernance, dans la vue, triés."""
    return sorted(normalize_tag_id(t.id) for t in read_tags(root))


def resolve_tags(
    known: Iterable[str], wanted: Iterable[str], subject: str = "object"
) -> tuple[str, ...]:
    """Les tags à ranger : normalisés, sans doublon, dans l'ordre saisi. Lève
    CartographieError `<subject>_tag_invalid` ou `<subject>_tag_unknown` (valeur citée) ;
    `subject` : `object`, ou `diagram` pour un modèle ou une séquence (ticket ee5256c9)."""
    vocabulary = set(known)
    kept: list[str] = []
    for value in wanted:
        tag = normalize_tag_id(value)
        if not is_valid_tag_id(tag):
            raise CartographieError(f"{subject}_tag_invalid", tag=value.strip())
        if tag not in vocabulary:
            raise CartographieError(f"{subject}_tag_unknown", tag=tag)
        if tag not in kept:
            kept.append(tag)
    return tuple(kept)


def tags_payload(vocabulary: list[str], tags: Iterable[str]) -> dict[str, Any]:
    """Les tags posés, chacun avec `known` (faux s'il a quitté le vocabulaire), et le
    vocabulaire pour en ajouter."""
    known = set(vocabulary)
    return {
        "tags": [{"tag": tag, "known": normalize_tag_id(tag) in known} for tag in tags],
        "vocabulary": vocabulary,
    }
