"""Le PDF et la page publique d'une version de contrat (tickets docflow 93a2df79 et 4fe25600) :
le mécanisme commun est dans `document.py`, le contenu propre à chaque format dans son
module (`files.py` pour un contrat de fichiers ; `openapi.py`, `graphql.py`, `wsdl.py` et
`avro.py` pour les contrats d'API, avec ce qui leur est commun dans `api.py`).

Pour ajouter un autre format : écrire son module, qui rend le contenu d'une version
(`ContentReader` ; un format d'API n'écrit que le rendu de son fichier, voir `api.py`), et
l'inscrire dans `RENDERERS`. Rien d'autre ne change, ni le mécanisme commun, ni le rendu
des autres formats. Un format absent de `RENDERERS` n'a ni PDF (« contract_pdf_unsupported »)
ni lien public (« contract_share_unsupported »).

Chaque format a l'un ou l'autre : un rendu dans `RENDERERS`, ou sa place dans `WITHOUT_PDF`
avec la raison. Un test vérifie que les deux couvrent exactement `FORMATS` : un format ajouté
sans décision le fait échouer."""

from __future__ import annotations

from ossie_studio.contrats.format import (
    FORMAT_AVRO,
    FORMAT_FILES,
    FORMAT_GRAPHQL,
    FORMAT_MESSAGES,
    FORMAT_OPENAPI,
    FORMAT_WSDL,
    Contract,
)
from ossie_studio.contrats.pdf.avro import avro_pdf_reader
from ossie_studio.contrats.pdf.document import (
    ContentReader,
    DocumentPdfSource,
    PdfContent,
    PdfDocument,
    PdfSource,
    PendingContent,
    pdf_documents,
    render_pdf,
)
from ossie_studio.contrats.pdf.files import files_pdf_reader
from ossie_studio.contrats.pdf.graphql import graphql_pdf_reader
from ossie_studio.contrats.pdf.openapi import openapi_pdf_reader
from ossie_studio.contrats.pdf.wsdl import wsdl_pdf_reader

RENDERERS: dict[str, ContentReader] = {
    FORMAT_FILES: files_pdf_reader,
    FORMAT_OPENAPI: openapi_pdf_reader,
    FORMAT_GRAPHQL: graphql_pdf_reader,
    FORMAT_WSDL: wsdl_pdf_reader,
    FORMAT_AVRO: avro_pdf_reader,
}

# Les formats qui n'ont pas de PDF, voulu ainsi :
# - `messages` (contrat MOM) : le PDF est hors du ticket qui a créé le format (49e90b62),
#   reporté à une demande de Gael ; il aura son propre ticket, et ira alors dans `RENDERERS`.
WITHOUT_PDF: frozenset[str] = frozenset({FORMAT_MESSAGES})


def pdf_renderer(contract: Contract) -> ContentReader | None:
    """Le rendu du contenu pour le format du contrat ; None : ce format n'a pas de PDF."""
    return RENDERERS.get(contract.format)


__all__ = [
    "RENDERERS",
    "WITHOUT_PDF",
    "ContentReader",
    "DocumentPdfSource",
    "PdfContent",
    "PdfDocument",
    "PdfSource",
    "PendingContent",
    "pdf_documents",
    "pdf_renderer",
    "render_pdf",
]
