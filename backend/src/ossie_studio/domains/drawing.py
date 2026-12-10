"""Ce que dessine un diagramme de datasets : le diagramme généré et les positions rangées
pour lui (tickets ca36a0b8, 947f7416, 579e0064, 2edcc93e).

L'API des domaines le rend au composant `<urban-class>` ; l'empreinte d'un cliché exposé
(ticket 91a40b5e) doit voir exactement la même chose que l'écran : les deux passent par ici.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import structlog

from ossie_studio.domains.diagram import DomainDiagram, HandLink, chosen_diagram, dataset_key
from ossie_studio.domains.documents import (
    AddedDiagram,
    Domain,
    DomainError,
    read_domain,
    read_layout,
)

log = structlog.get_logger(__name__)


def stored_positions(root: Path, domain: Domain, dataset: str | None = None) -> dict[str, Any]:
    """Les positions rangées pour le diagramme (ticket 05744921), par nom de dataset. Un
    fichier de mise en page invalide ne casse pas le diagramme : ses boîtes sont alors
    placées par le composant, et le défaut est journalisé."""
    try:
        return dict(read_layout(root, domain, dataset).positions)
    except DomainError as exc:
        log.warning("diagram_layout_unreadable", domain=domain.name, dataset=dataset, code=exc.code)
        return {}


def other_domains(root: Path, diagram: AddedDiagram) -> dict[str, Domain | None]:
    """Les domaines des datasets choisis dans un diagramme ajouté ; un domaine absent ou
    illisible vaut None (ses boîtes sont dites « introuvables »)."""
    out: dict[str, Domain | None] = {}
    for name in dict.fromkeys(o.domain for o in diagram.objects):
        try:
            out[name] = read_domain(root, name)
        except DomainError:
            out[name] = None
    return out


def added_drawing(
    home: str, diagram: AddedDiagram, domains: Mapping[str, Domain | None]
) -> tuple[DomainDiagram, dict[str, Any]]:
    """Le diagramme ajouté à dessiner et ses positions (par clé de dataset)."""
    objects = [(o.domain, o.dataset) for o in diagram.objects]
    hands = [
        HandLink(dataset_key(*lk.source), dataset_key(*lk.target), lk.label) for lk in diagram.links
    ]
    positions: dict[str, Any] = {
        dataset_key(o.domain, o.dataset): o.position for o in diagram.objects if o.position
    }
    return chosen_diagram(objects, domains, hands, home), positions
