"""Les documents de détail rattachés aux objets d'un type (ticket 2e089666, epic
« Cartographie — types et objets ») : processus BPMN, décisions DMN et diagrammes de
séquence, par standard de `x-details`.

L'écran d'un type en montre le nombre par standard accepté (« BPMN — 3 diagrammes
rattachés »), et l'écriture d'un type refuse de retirer un standard qui en a
(`type_details_in_use`), pour ne pas laisser de documents orphelins.

Un document est rattaché à l'objet que désigne son rattachement (`detail_in`, mêmes
règles que la fiche d'un objet) ; un fichier illisible n'est rattaché à rien. Une
séquence se lit par son annexe seule : le rattachement y est écrit, le Mermaid n'y est
pour rien.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ossie_studio.cartographie.decision import decision_path, list_decisions, parse_decision
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import BPMN, DMN, SEQUENCE
from ossie_studio.cartographie.process import list_processes, parse_process, process_path
from ossie_studio.cartographie.sequence import Sequence, annex_path, list_sequences, parse_annex
from ossie_studio.cartographie.space import Cartographie


@dataclass(frozen=True)
class AttachedDocument:
    standard: str  # bpmn, dmn ou sequence
    key: str
    name: str
    detail_of: str  # l'objet détaillé, `type/CLÉ`

    def payload(self) -> dict[str, str]:
        return {
            "standard": self.standard,
            "key": self.key,
            "name": self.name or self.key,
            "detail_of": self.detail_of,
        }


def _read(file: Path) -> str | None:
    try:
        return file.read_text(encoding="utf-8") if file.is_file() else None
    except (OSError, UnicodeDecodeError):
        return None


def _processes(root: Path, space: Cartographie) -> list[AttachedDocument]:
    out = []
    for key in list_processes(root):
        text = _read(root / process_path(key))
        try:
            process = parse_process(text) if text is not None else None
        except CartographieError:
            continue
        target = process.detail_in(space) if process is not None else None
        if process is not None and target is not None:
            out.append(AttachedDocument(BPMN, key, process.name, target))
    return out


def _decisions(root: Path, space: Cartographie) -> list[AttachedDocument]:
    out = []
    for key in list_decisions(root):
        text = _read(root / decision_path(key))
        try:
            decision = parse_decision(text) if text is not None else None
        except CartographieError:
            continue
        target = decision.detail_in(space) if decision is not None else None
        if decision is not None and target is not None:
            out.append(AttachedDocument(DMN, key, decision.name, target))
    return out


def _sequences(root: Path, space: Cartographie) -> list[AttachedDocument]:
    out = []
    for key in list_sequences(root):
        try:
            sequence = Sequence("", parse_annex(_read(root / annex_path(key))))
        except CartographieError:
            continue
        target = sequence.detail_in(space)
        if target is not None:
            out.append(AttachedDocument(SEQUENCE, key, sequence.name, target))
    return out


def attached_documents(root: Path, space: Cartographie, type_slug: str) -> list[AttachedDocument]:
    """Les documents de détail rattachés à un objet du type `type_slug`, quel que soit
    leur standard (le type peut ne plus l'accepter : le document est alors signalé à sa
    lecture), dans l'ordre des standards puis des clés."""
    found = _processes(root, space) + _decisions(root, space) + _sequences(root, space)
    return [d for d in found if space.objects[d.detail_of][1].type == type_slug]
