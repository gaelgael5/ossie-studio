"""Les sources publiées qui citent une connexion (ticket 7d7afcd3) : le compteur de
« Forges et connexions », et le refus de supprimer une connexion citée.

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
  connexion d'un autre, et sa source dira `connection_invalid` à son auteur ;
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
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities, load_capabilities_by_space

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
    conn: asyncpg.Connection, table: str, space_id: uuid.UUID | None = None
) -> dict[str, int]:
    """Slug de connexion → nombre de sources publiées qui la citent, pour toutes les
    connexions de `table` d'un coup (la liste de la page). `space_id` : les sources de
    cet espace seulement (une connexion d'espace ne sert que dans le sien, ticket
    bafcd5de)."""
    assert table in (FORGES, DATABASES)
    rows = await conn.fetch(
        f"SELECT connection, count(*) AS sources FROM "  # noqa: S608 — requête fixe
        f"(SELECT DISTINCT space_id, source, connection FROM ({_PUBLISHED}) m "
        "WHERE $2::uuid IS NULL OR space_id = $2) d "
        "GROUP BY connection",
        table == FORGES,
        space_id,
    )
    return {row["connection"]: int(row["sources"]) for row in rows}


async def db_citing_sources(
    conn: asyncpg.Connection, table: str, slug: str, space_id: uuid.UUID | None = None
) -> list[CitingSource]:
    """Les sources publiées qui citent la connexion `slug` de `table`, par espace ; celles
    de l'espace `space_id` seulement, s'il est donné."""
    assert table in (FORGES, DATABASES)
    rows = await conn.fetch(
        f"SELECT space_id, space, source, array_agg(branch ORDER BY branch) AS branches "  # noqa: S608
        f"FROM ({_PUBLISHED}) m WHERE connection = $2 AND ($3::uuid IS NULL OR space_id = $3) "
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
    conn: asyncpg.Connection,
    user: User,
    table: str,
    slug: str,
    *,
    space_id: uuid.UUID | None = None,
) -> None:
    """Refuse (409 `connection_used_by_sources`) la suppression d'une connexion que des
    sources publiées citent : elles ne se collecteraient plus, sans que personne soit
    prévenu — et son slug, redevenu libre, les ferait pointer sans bruit vers la
    connexion créée ensuite sous ce nom.

    Le refus nomme les premières sources, sauf celles des espaces où `user` ne lit pas
    les sources : le propriétaire d'une connexion n'a pas forcément accès aux espaces
    qui la citent, il n'en reçoit alors que le nombre.

    `space_id` : une connexion d'espace (ticket bafcd5de) ; seules les sources de son
    espace comptent, puisqu'elle ne sert que là."""
    citing = await db_citing_sources(conn, table, slug, space_id)
    if not citing:
        return
    everywhere = _READ_SOURCES in await load_capabilities(conn, user)
    by_space = {} if everywhere else await load_capabilities_by_space(conn, user.id)
    readable = [c for c in citing if everywhere or _READ_SOURCES in by_space.get(c.space_id, set())]
    raise ApiError(
        "connection_used_by_sources",
        status_code=409,
        count=len(citing),
        sources=", ".join(c.named() for c in readable[:NAMED_SOURCES]),
    )
