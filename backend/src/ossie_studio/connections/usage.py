"""Les sources publiées qui citent une connexion d'espace (ticket 7d7afcd3) : le compteur
de la section « Connexions de l'espace », et le refus de supprimer une connexion citée.
Les imports par API publiés qui citent une connexion d'API de l'espace suivent la même
règle (ticket 06e4a2f2, `imports/connection_citations.py`, `refuse_if_cited_by_imports`).

Une source ne cite qu'une connexion de son espace (ticket d6c0e8f2) : le compte se fait
dans l'espace de la connexion, et un même slug dans un autre espace, ou porté par une
connexion personnelle, est une autre connexion.

Une source cite sa connexion par son slug, dans son manifeste, rangé dans le dépôt de
l'espace. Aucune table ne relie les deux, et il n'en faut pas : Git est la source de
vérité (Règle — le travail vit dans Git, l'application est jetable, docflow ossie-studio,
Documentation), un manifeste peut arriver par un commit fait hors de l'application.

La réponse se lit dans l'**index des documents**, qui garde déjà, pour la vue publiée
de chaque branche, le manifeste lu de chaque source (`facts.manifest`,
`sources/raw_facts.py`) : une requête, sans relire aucun dépôt. Lire les manifestes dans
Git, branche par branche et espace par espace, aurait donné un compte toujours exact,
mais au prix d'un alignement de chaque copie à chaque affichage de la page.

Ce que cela veut dire :

- seules les sources **publiées** comptent. Le brouillon d'une personne est un travail
  en cours, que les autres ne voient pas : il ne bloque pas la suppression de la
  connexion d'un autre, et sa source dira `source_connection_not_in_space` à son auteur ;
- une source publiée sur plusieurs branches d'un espace est **une** source ;
- l'index est un cache de Git, tenu à jour par les passes de validation et les lectures :
  une branche jamais indexée, ou un manifeste poussé dans le dépôt et pas encore relu,
  n'est pas vu. Le compteur et le refus disent ce que l'application connaît.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from ossie_studio.errors import ApiError
from ossie_studio.imports.connection_citations import db_citing_imports
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities

FORGES = "connections"
DATABASES = "db_connections"
# Les sources nommées dans le refus : les premières, de quoi savoir où aller ; le nombre
# total est donné à part.
NAMED_SOURCES = 5
_READ_SOURCES = "sources:read"

# Les manifestes lisibles des vues publiées (`user_id IS NULL`), tels que la liste des
# sources les retient : lus strictement, et nommant la source de leur répertoire. Le
# type dit la table de la connexion : un même slug peut exister chez les forges et chez
# les bases ($1 : vrai pour les forges).
_PUBLISHED = """
    SELECT s.id AS space_id, s.name AS space, b.label AS branch,
           split_part(f.path, '/', 2) AS source,
           c.facts -> 'manifest' ->> 'connection' AS connection
    FROM doc_index_view v
    JOIN git_spaces s ON s.id = v.space_id
    JOIN space_branches b ON b.id = v.branch_id
    JOIN doc_index_file f ON f.view_id = v.id
    JOIN doc_index_content c ON c.id = f.content_id
    WHERE v.user_id IS NULL
      AND f.path LIKE 'sources/%/manifest.yaml'
      AND c.facts -> 'manifest' ->> 'ok' = 'true'
      AND c.facts -> 'manifest' ->> 'slug' = split_part(f.path, '/', 2)
      AND (c.facts -> 'manifest' ->> 'type' = 'git') = $1
"""


@dataclass(frozen=True)
class CitingSource:
    """Une source publiée qui cite la connexion, et les branches où elle l'est."""

    space_id: uuid.UUID
    space: str
    source: str
    branches: tuple[str, ...]

    def named(self) -> str:
        return f"{self.space} / {self.source} ({', '.join(self.branches)})"


async def db_citing_counts(
    conn: asyncpg.Connection, table: str, space_id: uuid.UUID
) -> dict[str, int]:
    """Slug de connexion → nombre de sources publiées de l'espace qui la citent, pour
    toutes les connexions de `table` de l'espace d'un coup (la liste de la section)."""
    assert table in (FORGES, DATABASES)
    rows = await conn.fetch(
        f"SELECT connection, count(*) AS sources FROM "  # noqa: S608 — requête fixe
        f"(SELECT DISTINCT space_id, source, connection FROM ({_PUBLISHED}) m "
        "WHERE space_id = $2) d "
        "GROUP BY connection",
        table == FORGES,
        space_id,
    )
    return {row["connection"]: int(row["sources"]) for row in rows}


async def db_citing_sources(
    conn: asyncpg.Connection, table: str, slug: str, space_id: uuid.UUID
) -> list[CitingSource]:
    """Les sources publiées de l'espace qui citent sa connexion `slug` de `table`."""
    assert table in (FORGES, DATABASES)
    rows = await conn.fetch(
        f"SELECT space_id, space, source, array_agg(branch ORDER BY branch) AS branches "  # noqa: S608
        f"FROM ({_PUBLISHED}) m WHERE connection = $2 AND space_id = $3 "
        "GROUP BY space_id, space, source ORDER BY space, source, space_id",
        table == FORGES,
        slug,
        space_id,
    )
    return [
        CitingSource(row["space_id"], row["space"], row["source"], tuple(row["branches"]))
        for row in rows
    ]


async def refuse_if_cited(
    conn: asyncpg.Connection, user: User, table: str, slug: str, space_id: uuid.UUID
) -> None:
    """Refuse (409 `connection_used_by_sources`) la suppression d'une connexion de l'espace
    que des sources publiées de cet espace citent : elles ne se collecteraient plus, sans
    que personne soit prévenu — et son slug, redevenu libre, les ferait pointer sans bruit
    vers la connexion créée ensuite sous ce nom.

    Le refus nomme les premières sources si `user` lit les sources de l'espace ; un
    administrateur de l'espace qui ne les lit pas n'en reçoit que le nombre."""
    citing = await db_citing_sources(conn, table, slug, space_id)
    if not citing:
        return
    readable = _READ_SOURCES in await load_capabilities(conn, user, space_id)
    named = citing[:NAMED_SOURCES] if readable else []
    raise ApiError(
        "connection_used_by_sources",
        status_code=409,
        count=len(citing),
        sources=", ".join(c.named() for c in named),
    )


async def refuse_if_cited_by_imports(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str
) -> None:
    """Refuse (409 `connection_used_by_imports`) la suppression d'une connexion d'API de
    l'espace que des imports publiés de cet espace citent (ticket 06e4a2f2) : ils ne
    s'exécuteraient plus, et son slug, redevenu libre, les ferait appeler sans bruit la
    connexion créée ensuite sous ce nom. Le refus donne leur nombre et nomme les premiers
    (référentiel ou type, libellé, branches) : seul un administrateur de l'espace
    supprime une connexion, et il lit l'espace."""
    citing = await db_citing_imports(conn, space_id, slug)
    if not citing:
        return
    raise ApiError(
        "connection_used_by_imports",
        status_code=409,
        count=len(citing),
        imports=", ".join(c.named() for c in citing[:NAMED_SOURCES]),
    )
