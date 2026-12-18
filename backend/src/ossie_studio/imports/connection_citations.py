"""Les imports publiés qui citent une connexion d'API de l'espace (epic 20eafba0, ticket
06e4a2f2) : le compteur de la section « Connexions de l'espace », et le refus de supprimer
une connexion citée.

Un import par API cite sa connexion par son slug, dans sa déclaration, rangée dans le
dépôt de l'espace : `referentiels/<nom>/imports/<slug>.yaml` pour un référentiel,
`cartographie/imports/<type>/<slug>.yaml` pour un type de la cartographie. Comme pour les
sources (`connections/usage.py`) : aucune table ne relie les deux, Git est la source de
vérité ; l'**index des documents** garde le slug cité (`import_connection`, `file_facts`),
seules les vues **publiées** comptent, et l'index dit ce que l'application connaît (une
branche jamais indexée n'est pas vue). Un import publié sur plusieurs branches de l'espace
est **un** import.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.imports.declaration import API_FORMATS, legacy_keys, parse_declaration
from ossie_studio.imports.errors import ImportsError
from ossie_studio.imports.secret_citations import declaration_place

FACT = "import_connection"


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """La connexion citée par la déclaration d'un import par API, et son libellé ; None
    pour tout autre fichier, une déclaration illisible, de l'ancien format ou sans
    connexion."""
    place = declaration_place(path)
    if place is None:
        return None
    slug = place[2]
    try:
        decl = parse_declaration(slug, data.decode("utf-8"))
    except (ImportsError, UnicodeDecodeError):
        return None
    if decl.format not in API_FORMATS or not decl.connection or legacy_keys(decl):
        return None
    return {FACT: {"connection": decl.connection, "label": decl.label.strip() or slug}}


@dataclass(frozen=True)
class CitingImport:
    """Un import publié de l'espace qui cite la connexion : sa cible (`referentiel`,
    `cartographie`), ce qui le porte (le nom du référentiel, le slug du type), son slug, son
    libellé et les branches où il est publié."""

    target: str
    owner: str
    slug: str
    label: str
    branches: tuple[str, ...]

    def named(self) -> str:
        return f"{self.owner} / {self.label} ({', '.join(self.branches)})"


# Les déclarations des vues publiées (`user_id IS NULL`) de l'espace ($1) qui citent une
# connexion, avec le slug cité.
_PUBLISHED = f"""
    SELECT b.label AS branch, f.path,
           c.facts -> '{FACT}' ->> 'connection' AS connection,
           c.facts -> '{FACT}' ->> 'label' AS label
    FROM doc_index_view v
    JOIN space_branches b ON b.id = v.branch_id
    JOIN doc_index_file f ON f.view_id = v.id
    JOIN doc_index_content c ON c.id = f.content_id
    WHERE v.user_id IS NULL
      AND v.space_id = $1
      AND f.path LIKE '%/imports/%.yaml'
      AND c.facts ? '{FACT}'
"""  # noqa: S608 — FACT est une constante du code, jamais une saisie


async def db_citing_counts(conn: asyncpg.Connection, space_id: uuid.UUID) -> dict[str, int]:
    """Slug de connexion d'API → nombre d'imports publiés de l'espace qui la citent."""
    rows = await conn.fetch(
        f"SELECT connection, count(DISTINCT path) AS imports FROM ({_PUBLISHED}) m "  # noqa: S608
        "GROUP BY connection",
        space_id,
    )
    return {row["connection"]: int(row["imports"]) for row in rows}


async def db_citing_imports(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str
) -> list[CitingImport]:
    """Les imports publiés de l'espace qui citent sa connexion d'API `slug`."""
    rows = await conn.fetch(
        f"SELECT path, min(label) AS label, array_agg(DISTINCT branch) AS branches "  # noqa: S608
        f"FROM ({_PUBLISHED}) m WHERE connection = $2 GROUP BY path ORDER BY path",
        space_id,
        slug,
    )
    out: list[CitingImport] = []
    for row in rows:
        place = declaration_place(row["path"])
        if place is None:
            continue
        target, owner, imp = place
        branches = tuple(sorted(row["branches"]))
        out.append(CitingImport(target, owner, imp, row["label"] or imp, branches))
    return out
