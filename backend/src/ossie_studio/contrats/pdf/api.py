"""Ce qui est commun au PDF et à la page publique des contrats d'API (ticket docflow 4fe25600,
epic « Diffuser un contrat d'API — page publique et PDF (OpenAPI, GraphQL, WSDL, Avro) »).

Chaque format d'API écrit seulement le rendu de son fichier (`ApiRender`) ; ce module
l'inscrit comme rendu de contenu (`api_reader`) et donne les parties communes :

- **toutes les sortes de versions se lisent** : déposée, récupérée par URL (copie gardée
  dans le contrat), Swagger 2.0 converti (le fichier de la version porte la conversion
  OpenAPI 3), marquée depuis raw (copie tenue par la collecte, en base : lue après la
  lecture de la vue) ;
- **une version qui ne se lit pas** (fichier absent, copie disparue, contenu invalide)
  lève ContractError au moment de finir : la page publique le dit pour cette version, la
  fiche refuse son PDF ;
- **les schémas complémentaires** d'une opération (`operation_schemas_html`) : leur nom,
  leur format, la phrase « comment reconnaître le message » et leurs versions. Leur texte
  n'est pas montré : Gael ne diffuse pas, pour le moment, le fichier lisible par un
  programme (confirmé par Gael le 9 décembre 2026).

Décisions de Gael (9 décembre 2026) valables pour les quatre formats : le même contenu que
la lecture facile de la fiche, **sans exemples**, **ni texte brut ni fichier d'origine**,
**sans relations Flux** (elles décrivent le système interne).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TypedDict

from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    read_content,
    version_content_path,
)
from ossie_studio.contrats.pdf.document import (
    ContentReader,
    PdfContent,
    PendingContent,
    failed,
)
from ossie_studio.contrats.pdf.html import Html, esc, join, mono, or_empty, table, tag
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.contrats.schema_model import OperationSchema

# Le rendu du fichier d'une version : (contenu, chemin du fichier, contrat, nom de la
# version) → le contenu du PDF. Le chemin dit, pour certains formats, comment lire le
# contenu (un JSON d'introspection GraphQL, un protocole Avro). Lève ContractError si le
# fichier ne se lit pas.
ApiRender = Callable[[bytes, str, Contract, str], PdfContent]

# Un type cité mais absent du fichier (lectures faciles GraphQL, WSDL et Avro).
UNDESCRIBED = "non décrit"

# Les libellés de la fiche (`contratSchemaFormatLabel`).
SCHEMA_FORMATS = {
    "json-schema": "JSON Schema",
    "avro": "Avro",
    "xsd": "XSD",
    "protobuf": "Protobuf",
}


def api_reader(render: ApiRender) -> ContentReader:
    """Le rendu de contenu d'un format d'API : le fichier de la version est repéré dans la
    vue (lu tout de suite s'il y est, une copie raw est lue en base ensuite), puis rendu
    par `render`."""

    def read(root: Path, raw: RawContracts, contract: Contract, name: str) -> PendingContent:
        version = contract.version(name)
        if version is None:
            return failed(ContractError("contract_version_not_found", name))
        rel = version_content_path(root, raw, contract, version)
        if rel is None:
            return failed(ContractError("contract_version_unavailable", name))

        def finish(data: bytes | None) -> PdfContent:
            if data is None:
                raise ContractError("contract_version_unavailable", name)
            return render(data, rel, contract, name)

        return PendingContent(finish=finish, rel=rel, found=read_content(root, raw, rel))

    return read


def schemas_of(contract: Contract, operation: str) -> tuple[OperationSchema, ...]:
    """Les schémas complémentaires rattachés à l'opération (même notation que la fiche :
    « METHODE /chemin » pour OpenAPI), dans l'ordre du contrat."""
    return tuple(s for s in contract.schemas if s.operation == operation)


def operation_schemas_html(schemas: tuple[OperationSchema, ...], heading: str = "h5") -> Html:
    """Les schémas complémentaires d'une opération ; aucun : rien."""
    if not schemas:
        return Html("")
    rows = [
        (
            esc(s.name),
            esc(SCHEMA_FORMATS.get(s.format, s.format)),
            or_empty(s.recognition),
            join((mono(v.name) for v in s.versions), ", ") if s.versions else or_empty(""),
        )
        for s in schemas
    ]
    headers = ("Schéma", "Format", "Comment reconnaître le message", "Versions")
    return Html(
        '<div class="op-schemas">'
        f"{tag(heading, esc('Schémas complémentaires'))}"
        f"{table(headers, rows, widths=(26, 14, 40, 20))}</div>"
    )


class TypeText(TypedDict):
    """Un type écrit dans la notation de son format : `before` + nom + `after` (`[`,
    `Element`, `!]!` en GraphQL). Son nom mène à sa description dans la page (`anchor`), ou
    il est marqué « non décrit » quand le fichier le cite sans le décrire."""

    before: str
    name: str
    after: str
    anchor: str  # "" : pas de lien (type de base, type non décrit)
    undescribed: bool


def type_html(text: TypeText) -> Html:
    """Le type, avec le lien vers sa description ou la mention « non décrit »."""
    name = (
        Html(f'<a href="#{text["anchor"]}">{esc(text["name"])}</a>')
        if text["anchor"]
        else esc(text["name"])
    )
    shown = Html(f'<span class="mono">{esc(text["before"])}{name}{esc(text["after"])}</span>')
    if text["undescribed"]:
        return Html(f'{shown} <span class="pill">{esc(UNDESCRIBED)}</span>')
    return shown


def required_html(required: bool) -> Html:
    if required:
        return Html('<span class="pill required">obligatoire</span>')
    return Html('<span class="pill">facultatif</span>')


def bullet_list(items: Sequence[Html]) -> Html:
    return Html("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")


def text_html(text: str, cls: str) -> Html:
    """Un texte du fichier (documentation WSDL, XSD ou Avro) : échappé, jamais lu comme du
    HTML, ses paragraphes et ses lignes gardés."""
    if not text:
        return Html("")
    paragraphs = (
        "<br>".join(esc(line) for line in block.split("\n")) for block in text.split("\n\n")
    )
    return Html("".join(f'<p class="{cls}">{p}</p>' for p in paragraphs))
