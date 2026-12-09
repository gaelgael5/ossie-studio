"""L'espace Contrats dans l'index des documents (ticket docflow 050b96ea, epic « Contrats —
espace Contrats et formats GraphQL / WSDL »).

Les processus BPMN et les décisions DMN sont listés par l'index ; les contrats aussi
désormais. L'index garde le texte du manifeste de chaque contrat
(`<domaine>.<clé>.contrat.yaml`) et celui de chaque document rédigé
(`<domaine>.<clé>.<document>.document.md`) : une recherche sur le nom d'un
contrat, ou sur un mot d'un document rédigé, retrouve le contrat sans relire les
fichiers. Un contrat déposé n'est pas collecté dans raw : l'index est le seul moyen de
le retrouver par la recherche. Les documents marqués depuis raw y sont déjà indexés
comme documents de raw : ils ne le sont pas une seconde fois ici.

Le texte utile d'un document rédigé (ticket c56a976a, `definitions.matching`) : la fiche
d'une définition dit dans quels documents son terme est employé, sans relire `contrats/`.

Le contrat de fichiers (ticket 65146a30, epic « Contrats de fichiers ») : le contenu d'une
version est rangé hors du manifeste (`<domaine>.<clé>.<version>.fichiers.yaml`). L'index en
garde ce qui le décrit — parties, fichiers, colonnes, clés du catalogue, listes et leurs
valeurs, descriptions des règles — et la liste des contrats ne reprend que celui de la
dernière version : une recherche rend le contrat une fois, par ce qu'il décrit aujourd'hui.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.contrats.files_model import FilesUnreadable, parse_files
from ossie_studio.contrats.format import (
    DOCUMENT_NATURE,
    DOCUMENT_SUFFIX,
    FILES_NATURE,
    is_manifest_file,
    split_contract_file,
)
from ossie_studio.repo_files import text_facts

MANIFEST_FACT = "contrat_manifest"
DOCUMENT_FACT = "contrat_text"
FILES_FACT = "contrat_files_text"


def is_manifest(path: str) -> bool:
    """`contrats/<domaine>.<clé>.contrat.yaml` : le manifeste d'un contrat."""
    return is_manifest_file(path)


def is_written_document(path: str) -> bool:
    """`contrats/<domaine>.<clé>.<document>.document.md` : un document rédigé."""
    return split_contract_file(path) is not None and path.endswith(
        f".{DOCUMENT_NATURE}{DOCUMENT_SUFFIX}"
    )


def is_files_content(path: str) -> bool:
    """`contrats/<domaine>.<clé>.<version>.fichiers.yaml` : le contenu d'une version d'un
    contrat de fichiers."""
    return split_contract_file(path) is not None and path.endswith(f".{FILES_NATURE}.yaml")


def files_text(text: str) -> str:
    """Ce qu'une recherche retrouve d'un contrat de fichiers : les noms, clés et
    descriptions de ce qu'il décrit, une ligne par élément. Un contenu illisible est
    gardé tel quel : il reste trouvable."""
    try:
        spec = parse_files(text)
    except FilesUnreadable:
        return text
    words: list[str] = []
    for party in spec.parties:
        words.append(f"{party.key} {party.name}")
    for data_file in spec.files:
        words.append(
            f"{data_file.key} {data_file.name} {data_file.name_pattern} {data_file.description}"
        )
        for column in data_file.columns:
            words.append(f"{column.name} {column.example} {column.description}")
            for key in column.multiple.keys if column.multiple else ():
                words.append(f"{key.key} {key.description}")
        for rule in data_file.rules:
            words.append(f"{rule.value} {rule.description}")
            words.extend(cell.note for cell in rule.cells if cell.note)
    for value_list in spec.lists:
        words.append(f"{value_list.key} {value_list.name} {value_list.description}")
        for value in value_list.values:
            words.append(f"{value.value} {value.description}")
    return "\n".join(" ".join(line.split()) for line in words if line.strip())


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le texte d'un manifeste de contrat ou d'un document rédigé ; None pour les autres
    fichiers (les versions déposées se listent par le manifeste). Pour le contenu d'une
    version d'un contrat de fichiers, ce qui le décrit (`files_text`). Pour un document rédigé,
    aussi son texte utile (`glossary_text`, ticket c56a976a), où l'on repère les termes du
    glossaire à la lecture (« Employé dans » de la fiche d'une définition)."""
    # Import local : les définitions lisent des modules proches de l'index.
    from ossie_studio.definitions.matching import text_facts as glossary_facts

    if is_manifest(path):
        return text_facts(MANIFEST_FACT, data)
    if is_files_content(path):
        facts = text_facts(FILES_FACT, data)
        text = facts[FILES_FACT]
        return {FILES_FACT: files_text(text)} if isinstance(text, str) else facts
    if is_written_document(path):
        facts = text_facts(DOCUMENT_FACT, data)
        text = facts[DOCUMENT_FACT]
        return {**facts, **glossary_facts(text)} if isinstance(text, str) else facts
    return None
