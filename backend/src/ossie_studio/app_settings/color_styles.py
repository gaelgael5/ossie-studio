"""Styles de couleur (Gael, 28/12/2026) : réglage global, un style au choix par espace.

Un style a un nom et trois couleurs : la barre du haut, son repère (le trait de l'entrée
ouverte, le logo) et les boutons, dont la couleur sert aussi aux liens. L'écran en calcule
les autres nuances (`frontend/src/colorStyle.ts`) et prévient pendant la saisie ; la même
règle de lisibilité est tenue ici, pour qu'aucun style illisible n'entre par l'API. Les deux
côtés relisent les mêmes cas (`frontend/src/colorStyleCases.json`).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

import asyncpg

NAME_MAX = 60
# Le fond des pages (`--bg` de `styles.css`), sur lequel un lien se lit. Il ne dépend pas du
# style ; il est plus foncé que le blanc des panneaux, donc le cas le plus difficile, et un
# texte blanc sur un bouton de cette couleur est alors lisible aussi.
PAGE_BACKGROUND = "#f1f5f7"
TEXT_CONTRAST = 4.5
MARK_CONTRAST = 3.0
_COLOR = re.compile(r"#[0-9a-f]{6}")


class ColorStyleError(Exception):
    """Refus d'un style : les champs en cause, chacun avec sa raison."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__("color_style_invalid")
        self.fields = fields


@dataclass(frozen=True)
class ColorStyle:
    id: uuid.UUID
    name: str
    bar: str
    accent: str
    button: str

    def payload(self) -> dict[str, str]:
        return {
            "id": str(self.id),
            "name": self.name,
            "bar": self.bar,
            "accent": self.accent,
            "button": self.button,
        }

    def audit_colors(self) -> list[str]:
        # L'audit n'admet que des textes ou des listes de textes.
        return [f"bar={self.bar}", f"accent={self.accent}", f"button={self.button}"]


def _luminance(color: str) -> float:
    """Luminance relative d'une couleur `#rrggbb` (WCAG 2.1)."""
    red, green, blue = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))

    def linear(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else float(((c + 0.055) / 1.055) ** 2.4)

    return 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue)


def contrast(one: str, other: str) -> float:
    """Rapport de contraste entre deux couleurs (WCAG 2.1), de 1 à 21."""
    low, high = sorted((_luminance(one), _luminance(other)))
    return (high + 0.05) / (low + 0.05)


def check(name: str, bar: str, accent: str, button: str) -> tuple[str, str, str, str]:
    """Le style reçu, mis au propre, ou la liste de tout ce qui ne va pas."""
    clean = " ".join(name.split())
    fields = []
    if not clean:
        fields.append("name_required")
    elif len(clean) > NAME_MAX:
        fields.append("name_too_long")
    colors = {
        "bar": bar.strip().lower(),
        "accent": accent.strip().lower(),
        "button": button.strip().lower(),
    }
    valid = {key: _COLOR.fullmatch(color) is not None for key, color in colors.items()}
    fields += [f"{key}_invalid" for key, ok in valid.items() if not ok]
    if (
        valid["bar"]
        and valid["accent"]
        and contrast(colors["accent"], colors["bar"]) < MARK_CONTRAST
    ):
        fields.append("accent_unreadable")
    if valid["button"] and contrast(colors["button"], PAGE_BACKGROUND) < TEXT_CONTRAST:
        fields.append("button_unreadable")
    if fields:
        raise ColorStyleError(fields)
    return clean, colors["bar"], colors["accent"], colors["button"]


_COLUMNS = "c.id, c.name, c.bar_color, c.accent_color, c.button_color"


def _row(row: asyncpg.Record) -> ColorStyle:
    return ColorStyle(
        row["id"], row["name"], row["bar_color"], row["accent_color"], row["button_color"]
    )


async def db_list_styles(conn: asyncpg.Connection) -> list[ColorStyle]:
    rows = await conn.fetch(f"SELECT {_COLUMNS} FROM color_styles c")  # noqa: S608
    # Tri par nom côté Python : l'ordre ne dépend pas de la collation de la base.
    return sorted((_row(r) for r in rows), key=lambda s: (s.name.casefold(), str(s.id)))


async def db_get_style(conn: asyncpg.Connection, style_id: uuid.UUID) -> ColorStyle | None:
    row = await conn.fetchrow(
        f"SELECT {_COLUMNS} FROM color_styles c WHERE c.id = $1",  # noqa: S608
        style_id,
    )
    return _row(row) if row else None


async def db_create_style(
    conn: asyncpg.Connection, values: tuple[str, str, str, str], user_id: uuid.UUID
) -> ColorStyle:
    try:
        row = await conn.fetchrow(
            "INSERT INTO color_styles AS c (name, bar_color, accent_color, button_color, "  # noqa: S608
            f"updated_by) VALUES ($1, $2, $3, $4, $5) RETURNING {_COLUMNS}",
            *values,
            user_id,
        )
    except asyncpg.UniqueViolationError:
        raise ColorStyleError(["name_taken"]) from None
    return _row(row)


async def db_update_style(
    conn: asyncpg.Connection,
    style_id: uuid.UUID,
    values: tuple[str, str, str, str],
    user_id: uuid.UUID,
) -> ColorStyle | None:
    try:
        row = await conn.fetchrow(
            "UPDATE color_styles AS c SET name = $2, bar_color = $3, accent_color = $4, "  # noqa: S608
            "button_color = $5, updated_by = $6, updated_at = now() "
            f"WHERE c.id = $1 RETURNING {_COLUMNS}",
            style_id,
            *values,
            user_id,
        )
    except asyncpg.UniqueViolationError:
        raise ColorStyleError(["name_taken"]) from None
    return _row(row) if row else None


async def db_delete_style(conn: asyncpg.Connection, style_id: uuid.UUID) -> bool:
    status = await conn.execute("DELETE FROM color_styles WHERE id = $1", style_id)
    return bool(status != "DELETE 0")


async def db_styles_by_space(conn: asyncpg.Connection) -> dict[uuid.UUID, ColorStyle]:
    """Le style de chaque espace qui en a un."""
    rows = await conn.fetch(
        f"SELECT s.id AS space_id, {_COLUMNS} FROM git_spaces s "  # noqa: S608
        "JOIN color_styles c ON c.id = s.color_style_id"
    )
    return {row["space_id"]: _row(row) for row in rows}


async def db_space_style(conn: asyncpg.Connection, space_id: uuid.UUID) -> ColorStyle | None:
    row = await conn.fetchrow(
        f"SELECT {_COLUMNS} FROM git_spaces s "  # noqa: S608
        "JOIN color_styles c ON c.id = s.color_style_id WHERE s.id = $1",
        space_id,
    )
    return _row(row) if row else None


async def db_set_space_style(
    conn: asyncpg.Connection, space_id: uuid.UUID, style_id: uuid.UUID | None
) -> None:
    await conn.execute(
        "UPDATE git_spaces SET color_style_id = $2 WHERE id = $1", space_id, style_id
    )
