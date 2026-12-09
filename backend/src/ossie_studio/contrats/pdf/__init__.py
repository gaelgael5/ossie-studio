"""Le PDF d'une version de contrat (ticket docflow 93a2df79) : le mécanisme commun est dans
`document.py`, le contenu propre à chaque format dans son module.

Pour ajouter le PDF d'un autre format (un contrat d'API, plus tard) : écrire son module, qui
rend un `PdfContent` à partir de la version, et l'inscrire dans `RENDERERS`. Rien d'autre ne
change, ni le mécanisme commun, ni le rendu des contrats de fichiers. Un format absent de
`RENDERERS` n'a pas de PDF (« contract_pdf_unsupported »)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ossie_studio.contrats.format import FORMAT_FILES, Contract
from ossie_studio.contrats.pdf.document import (
    PdfContent,
    PdfDocument,
    PdfSource,
    pdf_documents,
    render_pdf,
)
from ossie_studio.contrats.pdf.files import files_pdf_content

# Le contenu d'une version : (vue lue, contrat, nom de la version) → PdfContent. Lève
# ContractError si la version ne se lit pas.
ContentRenderer = Callable[[Path, Contract, str], PdfContent]

RENDERERS: dict[str, ContentRenderer] = {
    FORMAT_FILES: files_pdf_content,
}


def pdf_renderer(contract: Contract) -> ContentRenderer | None:
    """Le rendu du contenu pour le format du contrat ; None : ce format n'a pas de PDF."""
    return RENDERERS.get(contract.format)


__all__ = [
    "RENDERERS",
    "ContentRenderer",
    "PdfContent",
    "PdfDocument",
    "PdfSource",
    "pdf_documents",
    "pdf_renderer",
    "render_pdf",
]
