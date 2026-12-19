"""Ce que la liste des objets de cartographie montre d'un objet : un extrait de sa
documentation et ses premières propriétés renseignées.

Calculé une fois, pour l'écran et pour l'index des documents (ticket 06171fd3) : la
liste des objets se lit dans l'index sans relire les fichiers, et montre exactement la
même chose."""

from __future__ import annotations

import re
from typing import Any

from ossie_studio.cartographie.model import is_empty

EXCERPT_LENGTH = 180
SHOWN_PROPERTIES = 3

# Texte intégral des objets (Gael, 18/12/2026) : « les propriétés descriptions [sont]
# indexées en fulltext et les propriétés [peuvent] être cochées pour être indexées ». La
# documentation d'un objet l'est toujours ; une propriété ajoutée l'est quand son schéma porte
# `x-indexed: true`, ou, sans ce mot-clé, quand elle se saisit sur plusieurs lignes
# (`x-multiline`, une description). `x-indexed: false` retire une propriété multiligne.
INDEXED_KEY = "x-indexed"
DOCUMENTATION = "documentation"
# Le texte retenu par valeur : borné, pour qu'un objet au texte démesuré ne fasse pas grossir
# l'index de chaque vue (la recherche trouve encore ce qui en est le début).
TEXT_MAX = 20_000


def excerpt(markdown: str) -> str:
    """Le début de la documentation, sans la syntaxe Markdown la plus courante."""
    text = re.sub(r"[`*_>#\[\]()-]+", " ", markdown)
    text = " ".join(text.split())
    return text if len(text) <= EXCERPT_LENGTH else text[: EXCERPT_LENGTH - 1].rstrip() + "…"


def shown(value: Any) -> str:
    """Une valeur de propriété telle que la liste l'affiche."""
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, (list, dict)):
        return f"{len(value)} élément(s)"
    return str(value)


def shown_properties(properties: dict[str, Any]) -> list[dict[str, str]]:
    """Les premières propriétés renseignées, nom et valeur affichée."""
    return [
        {"name": name, "value": shown(value)}
        for name, value in properties.items()
        if not is_empty(value)
    ][:SHOWN_PROPERTIES]


def is_indexed(schema: Any) -> bool:
    """La propriété (son schéma) est-elle cherchée en texte intégral ? Voir `INDEXED_KEY`."""
    if not isinstance(schema, dict):
        return False
    flag = schema.get(INDEXED_KEY)
    if isinstance(flag, bool):
        return flag
    return schema.get("x-multiline") is True


def indexed_properties(properties: dict[str, Any]) -> list[str]:
    """Les propriétés ajoutées d'un type cherchées en texte intégral, dans leur ordre."""
    return [name for name, schema in properties.items() if is_indexed(schema)]


def _text(value: Any) -> str:
    # Un booléen ou un objet n'a pas de texte à chercher ; une liste, ses valeurs simples.
    if isinstance(value, bool) or value is None or isinstance(value, dict):
        return ""
    if isinstance(value, list):
        return " ".join(t for t in (_text(v) for v in value if not isinstance(v, list)) if t)
    return str(value)


def searchable_texts(documentation: str, properties: dict[str, Any]) -> dict[str, str]:
    """Le texte de chaque valeur qu'un type peut faire chercher : la documentation et chaque
    propriété renseignée. L'index le garde pour toutes ; c'est le type qui choisit, à la
    recherche (`indexed_properties`), si bien que cocher une case ne réindexe pas les objets."""
    out: dict[str, str] = {}
    if documentation.strip():
        out[DOCUMENTATION] = documentation.strip()[:TEXT_MAX]
    for name, value in properties.items():
        text = _text(value).strip()
        if text:
            out[name] = text[:TEXT_MAX]
    return out
