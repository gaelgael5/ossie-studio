"""La page publique d'un contrat (ticket docflow a5207031, epic « Diffuser un contrat — PDF et
lien public ») : ce qu'ouvre, sans compte, une personne qui a le lien du contrat.

Décisions de Gael reportées ici : un lien par contrat, qui ouvre la **dernière version
publiée** ; le lecteur choisit une version précédente parmi les versions publiées (pendant une
migration, le partenaire garde le même lien) ; « mise à jour le … » pour la version lue ; le
PDF de la version affichée se télécharge. Jamais un brouillon : la page est tirée de l'état
publié (voir `api/contrats_public.py`).

La page est produite par le serveur, sans l'application : aucun script, aucun appel d'API,
aucun lien vers le reste d'Ossie. Elle reprend la présentation du PDF (`contrats/pdf/`), à
l'écran : mêmes sections, même échappement de tout texte écrit par une personne. Un lien
inactif, un secret inventé, un contrat retiré : la même page « lien inactif », qui ne nomme
rien.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

from ossie_studio.contrats.format import ContractVersion
from ossie_studio.contrats.pdf.document import (
    API_CSS,
    PdfContent,
    PdfSource,
    description_html,
    documents_html,
    history_html,
)
from ossie_studio.contrats.pdf.html import Html, date_time, esc, facts, join, mono, or_empty


@dataclass(frozen=True)
class PublicPage:
    """Ce que la page montre : la version affichée (lue dans l'état publié), la description
    du contrat, les versions publiées et l'adresse du lien (`base`, sans barre finale)."""

    source: PdfSource
    description: str
    versions: Sequence[ContractVersion]
    base: str
    # False : la version ne se lit pas (son contenu est `UNREADABLE`), pas de PDF.
    pdf: bool = True


# Le contenu d'une version qui ne se lit pas (ticket 4fe25600) : rien de l'erreur.
UNREADABLE = PdfContent(
    title=Html(""),
    body=Html(
        '<section class="notice" role="status"><h2>Version non affichable</h2>'
        "<p>Cette version ne peut pas être affichée. Choisissez une autre version, ou "
        "signalez-le à la personne qui vous a transmis ce lien.</p></section>"
    ),
)


def version_href(base: str, name: str) -> str:
    return f"{base}?version={quote(name, safe='')}"


def pdf_href(base: str, name: str) -> str:
    return f"{base}/pdf?version={quote(name, safe='')}"


def attachment_href(base: str, name: str, document: str) -> str:
    """Le téléchargement d'un fichier joint de la version `name` (Gael, 24/12/2026)."""
    return f"{base}/fichier?version={quote(name, safe='')}&document={quote(document, safe='')}"


def public_page_html(page: PublicPage) -> str:
    source = page.source
    contract, version = source.contract, source.version
    title = f"{contract.name or contract.key} — version {version.name}"
    body = Html(
        f"{_head(page)}{history_html(source)}{source.content.body}"
        f"{documents_html(source.documents, lambda d: attachment_href(page.base, version.name, d))}"
    )
    return _document(title, Html(f"<main>{_scrollable(body)}</main>{_FOOTER}"))


def inactive_page_html() -> str:
    """La page d'un lien qui ne montre rien : désactivé, inventé, ou dont le contrat n'est
    plus là. Toujours la même, pour ne rien laisser deviner."""
    return _document(
        "Lien inactif",
        Html(
            '<main class="inactive"><h1>Lien inactif</h1>'
            "<p>Ce lien n'est plus actif. Demandez un nouveau lien à la personne qui vous "
            "l'a transmis.</p></main>"
        ),
    )


def unavailable_page_html() -> str:
    """La page d'un lien actif dont la version ne se lit pas pour le moment (forge
    injoignable, fichier illisible) : rien du contrat, rien de l'erreur."""
    return _document(
        "Page indisponible",
        Html(
            '<main class="inactive"><h1>Page indisponible</h1>'
            "<p>Cette page ne peut pas être affichée pour le moment. Réessayez plus tard.</p>"
            "</main>"
        ),
    )


def _head(page: PublicPage) -> Html:
    source = page.source
    contract, version = source.contract, source.version
    description = description_html(page.description)
    rows: list[tuple[str, Html]] = [
        ("Contrat", mono(contract.key)),
        ("Version", mono(version.name)),
        ("Mise à jour le", or_empty(date_time(version.updated_at))),
    ]
    return Html(
        '<header class="head">'
        '<p class="kicker">Spécification</p>'
        f"<h1>{esc(contract.name or contract.key)}</h1>"
        f'<p class="subtitle">Version {esc(version.name)}</p>{description}'
        f"{_versions(page)}{facts(rows)}{_pdf_button(page)}"
        f"{source.content.title}</header>"
    )


def _pdf_button(page: PublicPage) -> Html:
    if not page.pdf:
        return Html("")
    name = page.source.version.name
    return Html(
        f'<p><a class="button" href="{esc(pdf_href(page.base, name))}" download>'
        f"Télécharger le PDF de la version {esc(name)}</a></p>"
    )


def _versions(page: PublicPage) -> Html:
    """Les versions publiées, la plus récente d'abord ; celle affichée n'est pas un lien."""
    latest = page.versions[-1].name if page.versions else ""
    items = []
    for v in reversed(page.versions):
        label = Html(mono(v.name) + (esc(" (dernière)") if v.name == latest else ""))
        if v.name == page.source.version.name:
            items.append(Html(f'<li><span aria-current="page">{label}</span></li>'))
        else:
            href = esc(version_href(page.base, v.name))
            items.append(Html(f'<li><a href="{href}">{label}</a></li>'))
    return Html(
        '<nav class="versions" aria-label="Versions publiées">'
        f"<span>Versions publiées :</span><ul>{join(items)}</ul></nav>"
    )


def _scrollable(body: Html) -> Html:
    """Les tableaux défilent dans leur largeur sur un téléphone. Toute balise `<table>` de la
    page vient de ce code ou du markdown rendu (le texte d'une personne est échappé, il ne
    peut pas en contenir) : l'entourer ne touche à aucun texte écrit."""
    return Html(
        body.replace("<table", '<div class="scroll"><table').replace("</table>", "</table></div>")
    )


_FOOTER = Html("<footer><p>Spécification publiée avec Ossie Studio.</p></footer>")


def _document(title: str, body: Html) -> str:
    return (
        '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex, nofollow">'
        '<meta name="referrer" content="no-referrer">'
        f"<title>{esc(title)}</title><style>{_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )


_CSS = (
    ":root { color-scheme: light; }"
    " body { margin: 0; background: #f5f6f8; color: #1b1f24;"
    " font: 15px/1.5 system-ui, -apple-system, 'Segoe UI', Roboto, 'DejaVu Sans', sans-serif; }"
    " main { max-width: 1100px; margin: 0 auto; padding: 24px 16px 8px; background: #fff; }"
    " footer { max-width: 1100px; margin: 0 auto; padding: 8px 16px 24px; color: #666;"
    " font-size: 13px; }"
    " .mono, code, pre { font-family: ui-monospace, 'DejaVu Sans Mono', monospace; }"
    " .muted { color: #666; }"
    " h1 { font-size: 28px; line-height: 1.2; margin: 0 0 8px; }"
    " h2 { font-size: 21px; margin: 32px 0 8px; border-bottom: 1px solid #c9ced6;"
    " padding-bottom: 4px; }"
    " h3 { font-size: 17px; margin: 20px 0 6px; }"
    " h4 { font-size: 15px; margin: 16px 0 6px; }"
    " .kicker { text-transform: uppercase; letter-spacing: 2px; color: #666; font-size: 12px;"
    " margin: 0 0 4px; }"
    " .subtitle { font-size: 18px; color: #444; margin: 0 0 8px; }"
    " .description { margin: 8px 0 12px; }"
    " .versions { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: baseline;"
    " margin: 12px 0; }"
    " .versions ul { display: flex; flex-wrap: wrap; gap: 6px; list-style: none; margin: 0;"
    " padding: 0; }"
    " .versions a, .versions [aria-current] { display: inline-block; padding: 2px 10px;"
    " border: 1px solid #c9ced6; border-radius: 999px; text-decoration: none; color: #1b1f24; }"
    " .versions [aria-current] { background: #1b1f24; color: #fff; border-color: #1b1f24; }"
    " .versions [aria-current] .mono { color: #fff; }"
    " .button { display: inline-block; padding: 8px 14px; border-radius: 6px;"
    " background: #1f5fbf; color: #fff; text-decoration: none; font-weight: 600; }"
    " .button:focus-visible, .versions a:focus-visible { outline: 3px solid #f0b400;"
    " outline-offset: 2px; }"
    " .scroll { overflow-x: auto; margin: 6px 0 12px; }"
    " table { width: 100%; border-collapse: collapse; font-size: 13px; }"
    " .scroll > table:not(.facts) { min-width: 720px; }"
    " th, td { border: 1px solid #c9ced6; padding: 5px 7px; text-align: left;"
    " vertical-align: top; overflow-wrap: anywhere; }"
    " thead th { background: #eef1f4; font-size: 12px; }"
    " table.facts { width: auto; min-width: min(100%, 420px); font-size: 14px; }"
    " table.facts th { background: none; font-weight: normal; color: #555; }"
    " .file { margin-top: 40px; }"
    " .document pre { white-space: pre-wrap; overflow-wrap: anywhere; background: #f5f6f8;"
    " padding: 8px; }"
    " .document blockquote { border-left: 3px solid #c9ced6; margin: 0 0 8px;"
    " padding-left: 10px; color: #444; }"
    " .inactive { padding: 48px 16px; }"
    # Contrat d'API (ticket 4fe25600) : les blocs du PDF, puis ce qui change à l'écran
    # (ce qu'on donne et ce qu'on reçoit côte à côte quand la largeur le permet).
    f"{API_CSS}"
    " .op { padding-top: 12px; margin-top: 20px; }"
    " .give-get ul { padding-left: 20px; }"
    " .technical { font-size: 13px; }"
    " .api-objects .scroll > table { min-width: 600px; }"
    " a { color: #1f5fbf; }"
    " @media (min-width: 760px) { .give-get { display: grid;"
    " grid-template-columns: 1fr 1fr; gap: 0 24px; } }"
)
