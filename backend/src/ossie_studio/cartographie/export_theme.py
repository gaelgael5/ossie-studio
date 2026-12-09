"""Couleurs des exports Mermaid (Gael, 08/12/2026 : « ajoute un paramétrage des couleurs de
mermaid pour les exports ; par défaut reprends le thème d'Ossie Studio »).

Le thème d'Ossie est celui que le composant `urban-archimate` dessine dans l'écran d'un
modèle (son raccord dans `styles.css` et sa palette des couches) : blocs blancs bordés de
la couleur de leur couche ArchiMate, texte encre, filets gris. La base ne garde que les
couleurs changées par la page « Couleurs des exports » ; le reste suit ce thème, y compris
s'il évolue.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import asyncpg

FORMAT_MERMAID = "mermaid"

# Clé → couleur par défaut. Les couches gardent la palette du dessin (Okabe-Ito, lisible en
# cas de daltonisme) ; les autres viennent des jetons d'Ossie (`--panel`, `--text`…).
OSSIE_THEME: dict[str, str] = {
    "node_fill": "#ffffff",
    "node_text": "#0d1c26",
    "line": "#4f626e",
    "label_background": "#dcf1ee",
    "label_text": "#0a5a56",
    "frame_fill": "#f1f5f7",
    "frame_border": "#b4c3cc",
    "layer_strategy": "#d55e00",
    "layer_business": "#e69f00",
    "layer_application": "#0072b2",
    "layer_technology": "#009e73",
    "layer_physical": "#009e73",
    "layer_implementation": "#cc79a7",
    "layer_motivation": "#56b4e9",
    "layer_other": "#4f626e",
}
FONT = "IBM Plex Sans, system-ui, sans-serif"
_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


class ThemeError(Exception):
    def __init__(self, fields: list[str]) -> None:
        super().__init__("export_theme_invalid")
        self.fields = fields


def check(colors: dict[str, Any]) -> dict[str, str]:
    """Les couleurs reçues de la page : clés connues, couleurs « #rgb » ou « #rrggbb »
    (une couleur nommée ou une fonction CSS ne passe pas toujours dans Mermaid). Celles
    égales au thème d'Ossie ne sont pas gardées : elles le suivent."""
    # Ticket 3535728a : `fullmatch`, pas `match` — `$` admet un saut de ligne final, et la
    # couleur est recopiée telle quelle dans `classDef` (la ligne coupée perd ses couleurs).
    bad = [k for k, v in colors.items() if k not in OSSIE_THEME or not _COLOR.fullmatch(str(v))]
    if bad:
        raise ThemeError(sorted(bad))
    return {k: str(v).lower() for k, v in colors.items() if str(v).lower() != OSSIE_THEME[k]}


def merged(changed: dict[str, str]) -> dict[str, str]:
    # Repli volontaire (ticket 3535728a) : une valeur hors forme déjà rangée en base, d'avant
    # le contrôle exact, cède la place au thème d'Ossie au lieu de casser chaque export.
    kept = {k: v for k, v in changed.items() if k in OSSIE_THEME and _COLOR.fullmatch(v)}
    return {**OSSIE_THEME, **kept}


async def db_changed(conn: asyncpg.Connection, fmt: str = FORMAT_MERMAID) -> dict[str, str]:
    raw = await conn.fetchval("SELECT colors FROM export_themes WHERE format = $1", fmt)
    if raw is None:
        return {}
    data = json.loads(raw) if isinstance(raw, str) else raw
    return {str(k): str(v) for k, v in data.items()}


async def db_theme(conn: asyncpg.Connection, fmt: str = FORMAT_MERMAID) -> dict[str, str]:
    return merged(await db_changed(conn, fmt))


async def db_set(
    conn: asyncpg.Connection, changed: dict[str, str], user_id: uuid.UUID, fmt: str = FORMAT_MERMAID
) -> None:
    if not changed:
        await db_reset(conn, fmt)
        return
    await conn.execute(
        "INSERT INTO export_themes (format, colors, updated_by) VALUES ($1, $2::jsonb, $3) "
        "ON CONFLICT (format) DO UPDATE SET colors = EXCLUDED.colors, "
        "updated_by = EXCLUDED.updated_by, updated_at = now()",
        fmt,
        json.dumps(changed),
        user_id,
    )


async def db_reset(conn: asyncpg.Connection, fmt: str = FORMAT_MERMAID) -> bool:
    status = await conn.execute("DELETE FROM export_themes WHERE format = $1", fmt)
    return bool(status != "DELETE 0")
