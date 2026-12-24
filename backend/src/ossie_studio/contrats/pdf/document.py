"""Le PDF d'une version de contrat, partie commune à tous les formats (ticket docflow
93a2df79, epic « Diffuser un contrat — PDF et lien public »).

Gael veut diffuser ses contrats à des partenaires sans compte Ossie : « un document PDF
généré par Ossie », qui remplace les spécifications écrites à la main et se lit comme une
spécification. Décisions reportées ici :

- **un PDF par version** ; « mise à jour le … » y figure, la dernière version restant
  modifiable après publication ;
- **le mécanisme sert à tous les contrats** : cette partie (page de titre, historique des
  versions, documents, mention « Brouillon », production du PDF) ne dépend pas du format ;
  seul le contenu en dépend (`PdfContent`, rendu par le module du format, voir
  `contrats/pdf/__init__.py`) ;
- le PDF est produit **sur le serveur**, jamais dans le navigateur (le lien public servira
  le même PDF sans session), et c'est du texte, jamais une image.

Le PDF d'une version figée est **le même à chaque téléchargement** : l'historique s'arrête à
cette version (une version créée après ne la change pas), les dates du PDF sont celles de la
version et son identifiant est tiré de son contenu. Seule exception : la description, qui
est celle du contrat et non d'une version (ticket 2a5ac812) ; comme la page publique,
chaque version montre la description actuelle. Aucune ressource n'est chargée pendant
le rendu (ni fichier du serveur, ni réseau) : tout ce qu'écrit une personne y entre comme du
texte.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from weasyprint import HTML
from weasyprint.urls import URLFetcher

from ossie_studio.contrats.format import Contract, ContractDocument, ContractVersion
from ossie_studio.contrats.pdf.html import (
    Html,
    date_time,
    esc,
    facts,
    join,
    mono,
    muted,
    or_empty,
    table,
    tag,
)
from ossie_studio.contrats.pdf.markdown import markdown_html
from ossie_studio.contrats.raw import RawContracts

DRAFT = "Brouillon"

# Sans la bibliothèque HarfBuzz-Subset (l'image Docker l'installe), WeasyPrint réduit les
# polices avec fontTools, qui date chaque police du moment du rendu : deux téléchargements
# différeraient. fontTools lit cette date dans SOURCE_DATE_EPOCH (convention des
# constructions reproductibles) ; une date fixe rend le PDF identique octet pour octet.
os.environ.setdefault("SOURCE_DATE_EPOCH", "0")


@dataclass(frozen=True)
class PdfContent:
    """Ce que rend le format du contrat : ce qui s'ajoute à la page de titre (les parties
    d'un contrat de fichiers) et le corps, entre l'historique et les documents."""

    title: Html
    body: Html


@dataclass(frozen=True)
class PendingContent:
    """Le contenu d'une version, lu en deux temps (ticket 4fe25600). Dans la vue : le
    fichier de la version (`rel`) et ce qui s'y lit (`found`) ; une copie raw (version d'un
    contrat d'API marquée depuis raw) n'y est pas chargée, elle est lue en base après la
    lecture de la vue. Puis `finish` reçoit le contenu du fichier (None : aucun, ou
    indisponible) et rend le `PdfContent` ; il lève ContractError si la version ne se lit
    pas. Un format dont le contenu se lit entièrement dans la vue (contrat de fichiers)
    n'a pas de `rel` : `finish` ignore ce qu'il reçoit."""

    finish: Callable[[bytes | None], PdfContent]
    rel: str | None = None
    found: bytes | None = None


# Le rendu du contenu d'un format : (vue lue, raw de l'espace, contrat, nom de la version) →
# le contenu, à finir après la lecture de la vue. Ne lève pas : une version qui ne se lit
# pas lève au moment de finir (`failed`).
ContentReader = Callable[[Path, RawContracts, Contract, str], PendingContent]


def ready(content: PdfContent) -> PendingContent:
    """Un contenu déjà rendu dans la vue."""
    return PendingContent(finish=lambda _data: content)


def failed(error: Exception) -> PendingContent:
    """Une version qui ne se lit pas : l'erreur est levée au moment de finir."""

    def finish(_data: bytes | None) -> PdfContent:
        raise error

    return PendingContent(finish=finish)


@dataclass(frozen=True)
class PdfDocument:
    """Un document du contrat : son sujet et son markdown (None : indisponible, par exemple
    une copie raw disparue). Un fichier joint (`file`, son nom d'origine) n'a pas de texte :
    il est cité en annexe, par son nom, sans que son contenu soit recopié (Gael,
    24/12/2026)."""

    subject: str
    text: str | None
    key: str = ""
    file: str = ""


@dataclass(frozen=True)
class PdfSource:
    """Tout ce que le PDF montre, lu avant le rendu."""

    contract: Contract
    version: ContractVersion
    content: PdfContent
    documents: tuple[PdfDocument, ...] = ()
    # Lu dans un brouillon qui n'est pas publié : « Brouillon » sur chaque page.
    draft: bool = False


def pdf_documents(contract: Contract, name: str) -> tuple[ContractDocument, ...]:
    """Les documents du PDF de la version `name`, dans l'ordre du contrat : ceux du contrat
    entier et ceux de cette version ; ceux d'une autre version n'y sont pas."""
    return tuple(d for d in contract.documents if d.version in ("", name))


class _NoFetch(URLFetcher):  # type: ignore[misc]  # WeasyPrint n'est pas typé
    """Rien n'est chargé pendant le rendu : une image ou une feuille de style désignée par
    un document n'entre pas dans le PDF (le moteur l'ignore avec un avertissement)."""

    def fetch(self, url: str, headers: object = None) -> object:
        raise PermissionError(f"ressource refusée dans un PDF de contrat : {url}")


def render_pdf(source: PdfSource) -> bytes:
    """Le PDF de la version. Même source, même PDF, octet pour octet."""
    return pdf_from_html(contract_html(source))


def pdf_from_html(page: str) -> bytes:
    """La mise en pages d'une page de `contract_html` : même page, même PDF. Seul ce qui
    est dans la page entre dans le PDF, ce qui permet au cache (`cache.py`) de tirer sa
    clé de la page."""
    identifier = hashlib.sha256(page.encode("utf-8")).hexdigest()[:32].encode("ascii")
    pdf: bytes = HTML(string=page, url_fetcher=_NoFetch()).write_pdf(pdf_identifier=identifier)
    return pdf


def contract_html(source: PdfSource) -> str:
    """La page HTML que le moteur met en pages."""
    contract, version = source.contract, source.version
    title = f"{contract.name or contract.key} — version {version.name}"
    dates = (
        f'<meta name="dcterms.created" content="{esc(version.updated_at)}">'
        f'<meta name="dcterms.modified" content="{esc(version.updated_at)}">'
        if version.updated_at
        else ""
    )
    draft = f'<div class="draft-mark" aria-hidden="true">{DRAFT}</div>' if source.draft else ""
    return (
        '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        f"<title>{esc(title)}</title>{dates}"
        f'<meta name="generator" content="Ossie Studio"><style>{_css(source.draft)}</style>'
        f"</head><body>{draft}"
        f"{_title_page(source)}{history_html(source)}{source.content.body}"
        f"{documents_html(source.documents)}</body></html>"
    )


@dataclass(frozen=True)
class DocumentPdfSource:
    """Un document du contrat seul, en PDF (Gael, 24/12/2026 : « Je voudrais pouvoir le
    télécharger en pdf ») : le contrat, le document et son markdown, lus avant le rendu.
    `updated_at` : l'instant de sa dernière modification publiée (ISO), vide s'il n'est
    pas connu — un document lu dans un brouillon n'en a pas, il porte « Brouillon »."""

    contract: Contract
    document: ContractDocument
    text: str
    updated_at: str = ""
    draft: bool = False


def document_pdf_html(source: DocumentPdfSource) -> str:
    """La page HTML du PDF d'un document : un en-tête (le sujet du document, le contrat,
    la version qu'il désigne, sa date ou « Brouillon »), puis son markdown mis en forme,
    avec les mêmes règles que les documents du PDF d'une version (`markdown.py`)."""
    contract, document = source.contract, source.document
    name = contract.name or contract.key
    dates = (
        f'<meta name="dcterms.modified" content="{esc(source.updated_at)}">'
        if source.updated_at
        else ""
    )
    rows: list[tuple[str, Html]] = [("Contrat", Html(f"{esc(name)} {muted(contract.key)}"))]
    if document.version:
        rows.append(("Version du contrat", mono(document.version)))
    if source.draft:
        rows.append(("État", esc(f"{DRAFT} : document lu dans un brouillon non publié.")))
    else:
        rows.append(("Mise à jour le", or_empty(date_time(source.updated_at))))
    draft = f'<div class="draft-mark" aria-hidden="true">{DRAFT}</div>' if source.draft else ""
    body = markdown_html(source.text, shift=1) if source.text.strip() else muted("Document vide.")
    return (
        '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        f"<title>{esc(f'{document.subject} — {name}')}</title>{dates}"
        f'<meta name="generator" content="Ossie Studio"><style>{_css(source.draft)}</style>'
        f"</head><body>{draft}"
        '<section class="document-head">'
        '<p class="kicker">Document du contrat</p>'
        f'<h1 class="running-contract">{esc(document.subject)}</h1>'
        f'<p class="running-version">{esc(name)}</p>'
        f"{facts(rows)}</section>"
        f'<article class="document">{body}</article></body></html>'
    )


def _title_page(source: PdfSource) -> Html:
    contract, version = source.contract, source.version
    rows: list[tuple[str, Html]] = [
        ("Contrat", mono(contract.key)),
        ("Version", mono(version.name)),
        ("Mise à jour le", or_empty(date_time(version.updated_at))),
    ]
    if source.draft:
        rows.append(("État", esc(f"{DRAFT} : version lue dans un brouillon non publié.")))
    return Html(
        '<section class="title-page">'
        f'<p class="kicker">Spécification</p>'
        f'<h1 class="running-contract">{esc(contract.name or contract.key)}</h1>'
        f'<p class="running-version">Version {esc(version.name)}</p>'
        f"{description_html(contract.description)}"
        f"{facts(rows)}{source.content.title}</section>"
    )


def description_html(text: str) -> Html:
    """La description du contrat, sous son nom et sa version (ticket 2a5ac812) : la même
    sur la page publique et dans le PDF. Son markdown est mis en forme, titres descendus
    d'un niveau ; rien sans description."""
    if not text.strip():
        return Html("")
    return Html(f'<div class="description">{markdown_html(text, shift=1)}</div>')


def history_html(source: PdfSource) -> Html:
    """Les versions jusqu'à celle du PDF, la plus récente d'abord, chacune avec sa note."""
    versions = source.contract.versions
    rank = versions.index(source.version)
    rows = [
        (
            Html(mono(v.name) + (muted(" (ce document)") if v is source.version else "")),
            or_empty(date_time(v.updated_at)),
            or_empty(v.note),
        )
        for v in reversed(versions[: rank + 1])
    ]
    return Html(
        '<section class="history"><h2>Historique des versions</h2>'
        f"{table(('Version', 'Mise à jour le', 'Note de version'), rows, widths=(18, 24, 58))}"
        "</section>"
    )


def documents_html(
    documents: tuple[PdfDocument, ...], attachment_href: Callable[[str], str] | None = None
) -> Html:
    """Les documents du contrat, rendus depuis leur markdown, puis les fichiers joints en
    annexe, par leur nom. Sur la page publique, le nom d'un fichier joint est le lien qui
    le télécharge (`attachment_href`, de la clé du document) ; le PDF n'en a pas. Aucun
    document : pas de partie Documents ; aucun fichier joint : pas d'annexe."""
    written = tuple(d for d in documents if not d.file)
    attached = tuple(d for d in documents if d.file)
    return Html(_written_html(written) + _attachments_html(attached, attachment_href))


def _attachments_html(
    documents: tuple[PdfDocument, ...], href: Callable[[str], str] | None
) -> Html:
    if not documents:
        return Html("")
    rows = [
        (
            esc(d.subject),
            Html(f'<a href="{esc(href(d.key))}">{esc(d.file)}</a>') if href else esc(d.file),
        )
        for d in documents
    ]
    return Html(
        '<section class="attachments"><h2>Fichiers joints</h2>'
        f"{table(('Document', 'Fichier'), rows, widths=(50, 50))}</section>"
    )


def _written_html(documents: tuple[PdfDocument, ...]) -> Html:
    if not documents:
        return Html("")
    parts = [
        tag(
            "article",
            Html(
                tag("h3", esc(d.subject))
                + (
                    markdown_html(d.text, shift=3)
                    if d.text is not None
                    else muted("Document indisponible.")
                )
            ),
            "document",
        )
        for d in documents
    ]
    return Html(f'<section class="documents"><h2>Documents</h2>{join(parts)}</section>')


def _css(draft: bool) -> str:
    """La mise en page. « Brouillon » est en marge haute de chaque page et en filigrane."""
    draft_rules = (
        f'@top-center {{ content: "{DRAFT}"; color: #b42318; font-weight: bold;'
        " font-size: 12pt; letter-spacing: 2pt; }"
        if draft
        else ""
    )
    return (
        "@page { size: A4; margin: 20mm 15mm 18mm 15mm;"
        f" {draft_rules}"
        " @bottom-left { content: string(contract) ' — ' string(version);"
        " font-size: 7.5pt; color: #555; }"
        " @bottom-right { content: 'Page ' counter(page) ' / ' counter(pages);"
        " font-size: 7.5pt; color: #555; } }"
        " html { font-family: 'DejaVu Sans', sans-serif; font-size: 9pt; color: #1b1f24;"
        " line-height: 1.4; }"
        " .mono, code, pre { font-family: 'DejaVu Sans Mono', monospace; }"
        " .muted { color: #666; }"
        " h1 { font-size: 22pt; margin: 0 0 4pt; }"
        " h2 { font-size: 14pt; margin: 18pt 0 6pt; border-bottom: 1px solid #c9ced6;"
        " padding-bottom: 2pt; break-after: avoid; }"
        " h3 { font-size: 11.5pt; margin: 12pt 0 4pt; break-after: avoid; }"
        " h4 { font-size: 10pt; margin: 10pt 0 4pt; break-after: avoid; }"
        " h5, h6 { font-size: 9pt; margin: 8pt 0 3pt; break-after: avoid; }"
        " p { margin: 0 0 5pt; }"
        " .running-contract { string-set: contract content(); }"
        " .running-version { string-set: version content(); font-size: 13pt; color: #444;"
        " margin: 0 0 16pt; }"
        " .kicker { text-transform: uppercase; letter-spacing: 2pt; color: #666;"
        " margin: 60mm 0 6pt; font-size: 9pt; }"
        " .title-page { break-after: page; }"
        " .title-page h2 { margin-top: 24pt; }"
        " .title-page .description { margin: 0 0 16pt; }"
        " .title-page .description h2 { margin-top: 10pt; }"
        # Le PDF d'un document seul : un en-tête, pas de page de titre.
        " .document-head { margin: 0 0 14pt; border-bottom: 1px solid #c9ced6; }"
        " .document-head .kicker { margin: 0 0 4pt; }"
        " .document-head .running-version { margin: 0 0 8pt; }"
        " table { width: 100%; border-collapse: collapse; table-layout: fixed;"
        " margin: 4pt 0 8pt; font-size: 8pt; }"
        " th, td { border: 1px solid #c9ced6; padding: 3pt 4pt; text-align: left;"
        " vertical-align: top; overflow-wrap: anywhere; }"
        " thead th { background: #eef1f4; font-size: 7pt; overflow-wrap: break-word; }"
        " tr { break-inside: avoid; }"
        " table.facts { width: auto; min-width: 60%; font-size: 9pt; }"
        " table.facts th { background: none; width: 38mm; font-weight: normal; color: #555; }"
        " .file { break-before: page; }"
        # Une section par valeur reste sur une page quand elle y tient.
        " .value { break-inside: avoid; }"
        " .value-head, .rules-head { break-after: avoid; }"
        " .documents { break-before: page; }"
        " .document pre { white-space: pre-wrap; overflow-wrap: anywhere; background: #f5f6f8;"
        " padding: 4pt; }"
        " .document blockquote { border-left: 2pt solid #c9ced6; margin: 0 0 5pt;"
        " padding-left: 6pt; color: #444; }"
        " .draft-mark { position: fixed; top: 110mm; left: 0; right: 0; text-align: center;"
        " font-size: 72pt; font-weight: bold; color: rgba(180, 35, 24, 0.08);"
        " transform: rotate(-35deg); }"
        # Contrat d'API (ticket 4fe25600) : actions, ce qu'on donne et reçoit, objets.
        f"{API_CSS}"
    )


# Les blocs d'un contrat d'API (`api.py`, `openapi.py`), partagés avec la page publique : les
# couleurs des verbes sont celles de la lecture facile à l'écran, en plus sombre pour le
# texte blanc.
API_CSS = (
    " .api-operations, .api-objects { break-before: page; }"
    " .lead { font-size: 10.5pt; }"
    " .op { border-top: 1px solid #c9ced6; padding-top: 6pt; margin-top: 12pt; }"
    " .op-group + .op { border-top: none; margin-top: 4pt; }"
    " .op-head { break-after: avoid; }"
    " .verb { display: inline-block; padding: 1pt 5pt; border-radius: 3pt; color: #fff;"
    " background: #4b5563; font-size: 0.85em; }"
    " .verb-get { background: #1f6f43; } .verb-post { background: #1f5fbf; }"
    " .verb-put { background: #8a5a00; } .verb-patch { background: #6b4fbf; }"
    " .verb-delete { background: #b42318; }"
    " .verb-query { background: #1f6f43; } .verb-mutation { background: #1f5fbf; }"
    " .verb-subscription { background: #6b4fbf; } .verb-soap { background: #1f5fbf; }"
    " .verb-avro { background: #1f5fbf; }"
    " .part { margin: 4pt 0 2pt; } .rules { margin: 2pt 0; }"
    " .http { font-family: 'DejaVu Sans Mono', monospace; font-weight: normal; }"
    " .op-summary { font-weight: normal; color: #444; }"
    " .deprecated { font-weight: normal; color: #b42318; font-size: 0.85em; }"
    " .sentence { color: #444; font-style: italic; }"
    " .give-get ul { margin: 0 0 6pt; padding-left: 14pt; }"
    " .give-get li { margin-bottom: 2pt; }"
    " .pill { border: 1px solid #c9ced6; border-radius: 6pt; padding: 0 4pt;"
    " font-size: 0.85em; color: #444; }"
    " .pill.required { border-color: #b42318; color: #b42318; }"
    " .code { font-weight: bold; } .code-2 { color: #1f6f43; } .code-3 { color: #1f5fbf; }"
    " .code-4 { color: #8a5a00; } .code-5 { color: #b42318; }"
    " .small { font-size: 0.9em; }"
    " .object { margin-top: 10pt; } .object-head { break-after: avoid; }"
    " .notice { border: 1px solid #c9ced6; padding: 8pt; background: #f5f6f8; }"
)
