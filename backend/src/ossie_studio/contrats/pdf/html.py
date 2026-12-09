"""Fragments HTML du PDF d'un contrat (ticket docflow 93a2df79) : tout texte écrit par une
personne passe par `esc` avant d'entrer dans la page. Le type `Html` le rend vérifiable :
une fonction qui assemble la page n'accepte que des fragments déjà échappés, mypy refuse une
chaîne brute."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from html import escape
from typing import NewType

# Un fragment HTML sûr : construit par ce module, ou par `markdown_html`.
Html = NewType("Html", str)

EMPTY = Html('<span class="muted">—</span>')


def esc(value: str) -> Html:
    """Le texte échappé ; les retours à la ligne écrits par la personne sont gardés."""
    return Html(escape(value).replace("\n", "<br>"))


def mono(value: str) -> Html:
    return Html(f'<span class="mono">{esc(value)}</span>')


def muted(value: str) -> Html:
    return Html(f'<span class="muted">{esc(value)}</span>')


def join(parts: Iterable[Html], sep: str = "") -> Html:
    return Html(escape(sep).join(parts))


def lines(parts: Iterable[Html]) -> Html:
    """Des fragments l'un sous l'autre dans une même case."""
    return Html("<br>".join(parts))


def tag(name: str, content: Html, cls: str = "") -> Html:
    attr = f' class="{escape(cls)}"' if cls else ""
    return Html(f"<{name}{attr}>{content}</{name}>")


def or_empty(value: str, *, code: bool = False) -> Html:
    if not value:
        return EMPTY
    return mono(value) if code else esc(value)


def table(
    headers: Sequence[str],
    rows: Iterable[Sequence[Html]],
    *,
    widths: Sequence[int] = (),
    cls: str = "",
) -> Html:
    """Un tableau : son en-tête se répète en haut de chaque page quand il en dépasse une ;
    `widths` en pourcentage (des colonnes fixes : rien ne déborde, les valeurs longues
    passent à la ligne)."""
    cols = "".join(f'<col style="width:{w}%">' for w in widths)
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    attr = f' class="{escape(cls)}"' if cls else ""
    return Html(
        f"<table{attr}><colgroup>{cols}</colgroup><thead><tr>{head}</tr></thead>"
        f"<tbody>{body}</tbody></table>"
    )


def facts(pairs: Iterable[tuple[str, Html]]) -> Html:
    """Une liste « libellé : valeur » (description d'un fichier, page de titre)."""
    rows = "".join(f"<tr><th>{esc(label)}</th><td>{value}</td></tr>" for label, value in pairs)
    return Html(f'<table class="facts"><tbody>{rows}</tbody></table>')


def date_time(iso: str) -> str:
    """« 08/12/2026 à 10:00 UTC » : la date d'une version est enregistrée en UTC, le PDF
    le dit plutôt que de supposer le fuseau du lecteur."""
    if not iso:
        return ""
    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    return moment.strftime("%d/%m/%Y à %H:%M UTC")
