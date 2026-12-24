"""Répertoires virtuels de l'espace Documentation (tickets docflow cdebc9cc, epic
« Documentation » 7609b4d5, et 5c0bd047, epic « Thèmes »).

Gael : « Les contrats qui contiennent des documents sont visibles en virtuel comme pour
les thèmes. » La documentation d'un contrat **reste où elle est** — ses documents rédigés
sous `contrats/<clé>/documents/`, ses documents marqués depuis raw dans raw : rien n'est
copié ni écrit sous `documentation/`. L'arborescence la montre en plus, calculée à la
lecture : un contrat qui a au moins un document, et ses documents.

Un document rédigé a la nature « local » ; un document marqué depuis raw, la nature
« copie de raw » (il vient d'une source et se lit seulement) : les pictogrammes et les
filtres de l'espace Documentation s'y appliquent tels quels.

Les thèmes suivent le même principe (`theme_directories`). Gael : « Dans la documentation
on doit aussi être capable de voir les thèmes comme des répertoires thématiques que l'on
peut explorer comme si c'était dans la documentation. » Un thème reste sous
`themes/<slug>/` et ses éléments à leur emplacement habituel : l'arborescence reçoit, pour
chaque thème, **tous** ses éléments — objets de la cartographie, modèles, séquences,
processus, décisions, documents référencés — et ses documents locaux, sous la forme que
reçoit l'écran d'un thème (`themes.shown`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.contrats.format import (
    ContractError,
    contract_manifests,
    document_content_path,
    read_manifest,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.documentation.format import NATURE_LOCAL, NATURE_RAW_COPY
from ossie_studio.themes.elements import ElementReader
from ossie_studio.themes.format import read_themes
from ossie_studio.themes.shown import Sight, theme_content


@dataclass(frozen=True)
class ContractDocumentEntry:
    key: str
    subject: str
    nature: str
    # Document marqué depuis raw : sa source et son chemin ; vides pour un document rédigé.
    source: str
    path: str
    # Faux : le fichier rédigé manque, ou la cible dans raw a disparu.
    available: bool
    # Fichier joint (Gael, 24/12/2026) : son nom d'origine ; vide pour un autre document.
    file: str = ""

    def payload(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "subject": self.subject,
            "nature": self.nature,
            "source": self.source,
            "path": self.path,
            "available": self.available,
            "file": self.file,
        }


@dataclass(frozen=True)
class ContractDirectory:
    """Un contrat documenté : sa clé, son nom et ses documents, dans l'ordre du manifeste."""

    key: str
    name: str
    documents: tuple[ContractDocumentEntry, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "documents": [d.payload() for d in self.documents],
        }


def contract_directories(root: Path, raw: RawContracts | None) -> list[ContractDirectory]:
    """Les contrats qui ont au moins un document, par ordre de dossier. Seuls les
    manifestes sont lus (ni versions, ni contenus) ; un manifeste illisible est passé —
    l'espace Contrats le signale déjà."""
    out: list[ContractDirectory] = []
    seen: set[str] = set()
    for path in contract_manifests(root):
        try:
            # Avec son domaine (nom du manifeste, 07/12/2026) : un document rédigé se lit
            # au nom à plat qu'il désigne.
            contract = read_manifest(root, path)
        except (OSError, UnicodeDecodeError, ContractError):
            continue
        if contract.key in seen or not contract.documents:
            continue
        seen.add(contract.key)
        out.append(
            ContractDirectory(
                key=contract.key,
                name=contract.name,
                documents=tuple(
                    ContractDocumentEntry(
                        key=d.key,
                        subject=d.subject,
                        # Un fichier joint est rangé dans l'espace, comme un rédigé.
                        nature=NATURE_RAW_COPY if d.origin == "raw" else NATURE_LOCAL,
                        source=d.source,
                        path=d.path,
                        available=document_content_path(root, raw, contract, d) is not None,
                        file=d.file,
                    )
                    for d in contract.documents
                ),
            )
        )
    return out


def theme_directories(root: Path, sight: Sight) -> list[dict[str, Any]]:
    """Les thèmes de l'espace, triés par label, chacun avec son contenu tel que l'écran
    d'un thème le reçoit : `elements` (ses références, avec le titre de l'élément ;
    `exists` faux pour une référence cassée, nul sans le droit de lire l'élément) et
    `documents` (ses documents locaux). Un thème vide est rendu, vide. Un thème au
    manifeste absent ou illisible est passé — le menu « Thèmes » le signale déjà."""
    reader = ElementReader(root)
    return [
        {"slug": theme.slug, "label": theme.label, **theme_content(root, theme, sight, reader)}
        for theme in read_themes(root).themes
    ]
