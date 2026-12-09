"""Les documents du contrat dans le PDF (ticket docflow 93a2df79) : leur markdown rendu en
HTML. Le HTML écrit dans un document n'est **pas** interprété (rendu comme du texte) : le
PDF est produit sur le serveur, une balise écrite par une personne ne doit rien y charger.
Les images et liens restent ce que le markdown dit ; le moteur ne charge aucune ressource
(voir `document.py`)."""

from __future__ import annotations

from markdown_it import MarkdownIt

from ossie_studio.contrats.pdf.html import Html

# CommonMark, tableaux et texte barré ; aucun HTML brut, aucun lien deviné.
_MD = (
    MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})
    .enable("table")
    .enable("strikethrough")
)


def markdown_html(text: str, *, shift: int = 0) -> Html:
    """Le markdown en HTML. `shift` descend les titres d'autant de niveaux (un « # » d'un
    document se range sous le titre de ce document), sans dépasser le sixième."""
    tokens = _MD.parse(text)
    if shift:
        for token in tokens:
            if token.type in ("heading_open", "heading_close"):
                token.tag = f"h{min(int(token.tag[1]) + shift, 6)}"
    return Html(_MD.renderer.render(tokens, _MD.options, {}))
