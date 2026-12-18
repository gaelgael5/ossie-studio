"""Les imports publiés qui citent un secret (ticket 666d7d9a ; décision A de Gael du 9
décembre 2026, ticket 1491e6ba ; réindexation acceptée par Gael le 11/12/2026).

Un import par API de l'ancien format (avant le ticket 06e4a2f2, qui le fait citer une
connexion d'API de son espace) cite son secret par son slug, dans sa déclaration, rangée
dans le dépôt de l'espace : `referentiels/<nom>/imports/<slug>.yaml` pour un référentiel,
`cartographie/imports/<type>/<slug>.yaml` pour un type de la cartographie. Aucune table ne
relie les deux, et il n'en faut pas : Git est la source de vérité.

L'**index des documents** garde ce slug (`import_secret`, `file_facts`) ; la page Secrets
nomme ainsi, pour un secret au partage jamais réglé, les imports publiés qui le citent,
sans relire aucun dépôt — avant que l'un d'eux ne soit refusé. Comme pour les connexions
(`connections/usage.py`) : seules les vues **publiées** comptent, et l'index dit ce que
l'application connaît (une branche jamais indexée n'est pas vue). Jamais une valeur : une
déclaration n'en porte pas.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.imports.declaration import API_FORMATS, legacy_secret, parse_declaration
from ossie_studio.imports.errors import ImportsError
from ossie_studio.referentiels.repo import IMPORTS_DIR as REFERENTIEL_IMPORTS
from ossie_studio.referentiels.repo import REFERENTIELS_DIR
from ossie_studio.slugs import is_valid_slug

FACT = "import_secret"
REFERENTIEL = "referentiel"
CARTOGRAPHIE = "cartographie"
# Le dossier des imports des types de la cartographie (`cartographie.import_target`, qui
# tire tout le service de la cartographie : pas importé par l'index).
CARTO_IMPORTS = ("cartographie", "imports")


def declaration_place(path: str) -> tuple[str, str, str] | None:
    """(cible, propriétaire, slug) d'une déclaration d'import ; None pour un autre fichier
    (dont `<slug>.provenance.yaml`, au slug invalide)."""
    parts = path.split("/")
    if len(parts) != 4 or not parts[3].endswith(".yaml"):
        return None
    slug = parts[3][: -len(".yaml")]
    if parts[0] == REFERENTIELS_DIR and parts[2] == REFERENTIEL_IMPORTS:
        place = (REFERENTIEL, parts[1], slug)
    elif (parts[0], parts[1]) == CARTO_IMPORTS:
        place = (CARTOGRAPHIE, parts[2], slug)
    else:
        return None
    return place if is_valid_slug(place[1]) and is_valid_slug(slug) else None


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le secret cité par la déclaration d'un import par API, et son libellé ; None pour
    tout autre fichier, une déclaration illisible ou un import sans secret."""
    place = declaration_place(path)
    if place is None:
        return None
    slug = place[2]
    try:
        decl = parse_declaration(slug, data.decode("utf-8"))
    except (ImportsError, UnicodeDecodeError):
        return None
    secret = legacy_secret(decl)
    if decl.format not in API_FORMATS or not secret:
        return None
    return {FACT: {"secret": secret, "label": decl.label.strip() or slug}}


@dataclass(frozen=True)
class CitingImport:
    """Un import publié qui cite le secret : où (espace, branche), sa cible (`referentiel`,
    `cartographie`), ce qui le porte (le nom du référentiel, le slug du type), son slug et
    son libellé."""

    space_id: uuid.UUID
    space: str
    branch: str
    target: str
    owner: str
    slug: str
    label: str

    def payload(self) -> dict[str, str]:
        return {
            "space": self.space,
            "branch": self.branch,
            "target": self.target,
            "owner": self.owner,
            "import": self.slug,
            "label": self.label,
        }


# Les déclarations des vues publiées (`user_id IS NULL`) qui citent l'un des secrets ($1).
_PUBLISHED = """
    SELECT s.id AS space_id, s.name AS space, b.label AS branch, f.path,
           c.facts -> 'import_secret' ->> 'secret' AS secret,
           c.facts -> 'import_secret' ->> 'label' AS label
    FROM doc_index_view v
    JOIN git_spaces s ON s.id = v.space_id
    JOIN space_branches b ON b.id = v.branch_id
    JOIN doc_index_file f ON f.view_id = v.id
    JOIN doc_index_content c ON c.id = f.content_id
    WHERE v.user_id IS NULL
      AND f.path LIKE '%/imports/%.yaml'
      AND c.facts -> 'import_secret' ->> 'secret' = ANY($1::text[])
    ORDER BY s.name, s.id, b.label, f.path
"""


async def db_imports_citing(
    conn: asyncpg.Connection, slugs: list[str]
) -> dict[str, list[CitingImport]]:
    """Slug de secret → les imports publiés qui le citent, branche par branche."""
    if not slugs:
        return {}
    out: dict[str, list[CitingImport]] = {}
    for row in await conn.fetch(_PUBLISHED, slugs):
        place = declaration_place(row["path"])
        if place is None:
            continue
        target, owner, slug = place
        out.setdefault(row["secret"], []).append(
            CitingImport(
                row["space_id"], row["space"], row["branch"], target, owner, slug, row["label"]
            )
        )
    return out
