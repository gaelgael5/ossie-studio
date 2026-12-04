"""L'espace Contrats dans l'index des documents (ticket docflow 050b96ea, epic « Contrats —
espace Contrats et formats GraphQL / WSDL »).

Les processus BPMN et les décisions DMN sont listés par l'index ; les contrats aussi
désormais. L'index garde le texte du manifeste de chaque contrat (`contrat.yaml`) et
celui de chaque document rédigé (`documents/<clé>.md`) : une recherche sur le nom d'un
contrat, ou sur un mot d'un document rédigé, retrouve le contrat sans relire les
fichiers. Un contrat déposé n'est pas collecté dans raw : l'index est le seul moyen de
le retrouver par la recherche. Les documents marqués depuis raw y sont déjà indexés
comme documents de raw : ils ne le sont pas une seconde fois ici.

Le texte utile d'un document rédigé (ticket c56a976a, `definitions.matching`) : la fiche
d'une définition dit dans quels documents son terme est employé, sans relire `contrats/`.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.contrats.format import CONTRATS_DIR, DOCUMENT_SUFFIX, DOCUMENTS_DIR, MANIFEST_NAME
from ossie_studio.repo_files import text_facts

MANIFEST_FACT = "contrat_manifest"
DOCUMENT_FACT = "contrat_text"


def is_manifest(path: str) -> bool:
    """`contrats/<dossier>/contrat.yaml` : le manifeste d'un contrat."""
    parts = path.split("/")
    return len(parts) == 3 and parts[0] == CONTRATS_DIR and parts[2] == MANIFEST_NAME


def is_written_document(path: str) -> bool:
    """`contrats/<dossier>/documents/<clé>.md` : un document rédigé."""
    parts = path.split("/")
    return (
        len(parts) == 4
        and parts[0] == CONTRATS_DIR
        and parts[2] == DOCUMENTS_DIR
        and parts[3].endswith(DOCUMENT_SUFFIX)
    )


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le texte d'un manifeste de contrat ou d'un document rédigé ; None pour les autres
    fichiers (les versions déposées se listent par le manifeste). Pour un document rédigé,
    aussi son texte utile (`glossary_text`, ticket c56a976a), où l'on repère les termes du
    glossaire à la lecture (« Employé dans » de la fiche d'une définition)."""
    # Import local : les définitions lisent des modules proches de l'index.
    from ossie_studio.definitions.matching import text_facts as glossary_facts

    if is_manifest(path):
        return text_facts(MANIFEST_FACT, data)
    if is_written_document(path):
        facts = text_facts(DOCUMENT_FACT, data)
        text = facts[DOCUMENT_FACT]
        return {**facts, **glossary_facts(text)} if isinstance(text, str) else facts
    return None
