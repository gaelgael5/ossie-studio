"""Les cibles des usages en place d'un secret (faille H4, migration 0140).

Elles servent à ne rien casser quand un secret devient lié à ses cibles
(`secretstore/targets.py`) :

- **au démarrage**, une fois par secret d'avant la migration (`allowed_targets` NULL) :
  un secret partagé reçoit les cibles de tous ses usages actuels, imports par API compris ;
  sans usage, aucune (personne d'autre que l'administrateur ne s'en sert tant qu'il n'en
  pose pas). Les autres secrets reçoivent une liste vide. Fait par le serveur et non en
  SQL : la forme d'une cible doit être exactement celle que l'envoi compare, et les
  imports citent leur secret dans les fichiers des branches ;
- **quand l'administrateur partage un secret** : il garde les cibles des objets de
  l'application qui le désignent déjà (ses connexions, son serveur de mail…), pour que le
  partage ne coupe pas ce qui marche. Pas celles des imports : une déclaration d'import
  peut citer n'importe quel slug sans que personne l'ait choisi (c'est un fichier de la
  branche) ; en reprendre l'adresse au partage ferait choisir la cible par qui l'a écrite.

Chaque table qui désigne un secret dit où il part (`_TABLE_TARGETS`) : un ticket qui
ajoute un usage à `usages.SECRET_USAGES` ajoute sa cible ici, sinon la reprise échoue.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path

import asyncpg
import structlog

from ossie_studio.companions.settings import app_secret_target
from ossie_studio.databases.registry import secret_target as db_secret_target
from ossie_studio.doc_index.service import blob_reader
from ossie_studio.imports.api_auth import parse_auth
from ossie_studio.imports.declaration import API_FORMATS, GRAPHQL, parse_declaration
from ossie_studio.imports.errors import ImportsError
from ossie_studio.imports.graphql_request import parse_graphql_request
from ossie_studio.imports.rest import secret_targets as import_secret_targets
from ossie_studio.imports.rest_request import RestRequestError, parse_request
from ossie_studio.imports.secret_citations import FACT, declaration_place
from ossie_studio.secretstore.targets import http_target
from ossie_studio.secretstore.usages import SECRET_USAGES

log = structlog.get_logger(__name__)

TargetsOf = Callable[[asyncpg.Connection, str], Awaitable[list[str | None]]]


def _url_column(table: str, slug_column: str, url_column: str) -> TargetsOf:
    """Les objets d'une table qui envoient le secret à l'adresse d'une de leurs colonnes."""

    async def targets(conn: asyncpg.Connection, slug: str) -> list[str | None]:
        rows = await conn.fetch(
            f"SELECT {url_column} AS url FROM {table} WHERE {slug_column} = $1",  # noqa: S608
            slug,
        )
        return [http_target(row["url"]) for row in rows]

    return targets


async def _db_connections(conn: asyncpg.Connection, slug: str) -> list[str | None]:
    # Le secret client et le jeton de rafraîchissement partent au même endroit.
    rows = await conn.fetch(
        "SELECT engine, params FROM db_connections WHERE $1 IN (secret_slug, token_secret_slug)",
        slug,
    )
    found: list[str | None] = []
    for row in rows:
        params = row["params"]
        if isinstance(params, str):
            params = json.loads(params)
        found.append(db_secret_target(row["engine"], params or {}))
    return found


async def _companion_settings(conn: asyncpg.Connection, slug: str) -> list[str | None]:
    rows = await conn.fetch(
        "SELECT companion_id FROM companion_settings WHERE secret_slug = $1", slug
    )
    return [app_secret_target(row["companion_id"]) for row in rows]


async def _mcp_activations(conn: asyncpg.Connection, slug: str) -> list[str | None]:
    # Accès individuel d'une personne à un MCP : son jeton part au serveur MCP. Usage fait
    # au nom de la personne, hors de `SECRET_USAGES`.
    rows = await conn.fetch(
        "SELECT s.url FROM companion_mcp_activations a "
        "JOIN companion_mcp_servers s ON s.id = a.server_id WHERE a.secret_slug = $1",
        slug,
    )
    return [http_target(row["url"]) for row in rows]


# Où part le secret désigné par chaque colonne de `SECRET_USAGES`. Les adresses déduites
# par le serveur (API d'une forge, point d'accès du jeton découvert chez un fournisseur
# OIDC ou chez le serveur d'autorisation d'un MCP) suivent l'adresse réglée sur l'objet.
_TABLE_TARGETS: dict[tuple[str, str], TargetsOf] = {
    ("connections", "secret_slug"): _url_column("connections", "secret_slug", "url"),
    ("oidc_connectors", "client_secret_slug"): _url_column(
        "oidc_connectors", "client_secret_slug", "issuer"
    ),
    ("db_connections", "secret_slug"): _db_connections,
    ("db_connections", "token_secret_slug"): _db_connections,
    ("mail_server", "secret_slug"): _url_column("mail_server", "secret_slug", "url"),
    ("companion_settings", "secret_slug"): _companion_settings,
    # Le jeton de flux part à l'adresse à laquelle il a été confié (ticket e88b2f7b).
    ("branch_watches", "feed_secret_slug"): _url_column(
        "branch_watches", "feed_secret_slug", "feed_url"
    ),
    ("companion_mcp_servers", "oauth_secret_slug"): _url_column(
        "companion_mcp_servers", "oauth_secret_slug", "url"
    ),
    ("companion_mcp_servers", "global_secret_slug"): _url_column(
        "companion_mcp_servers", "global_secret_slug", "url"
    ),
    ("companion_connections", "secret_slug"): _url_column(
        "companion_connections", "secret_slug", "base_url"
    ),
}


def _merged(*groups: Iterable[str | None]) -> list[str]:
    """Les cibles lisibles, dans l'ordre et sans doublon."""
    kept: dict[str, None] = {}
    for group in groups:
        for target in group:
            if target:
                kept[target] = None
    return list(kept)


async def db_usage_targets(conn: asyncpg.Connection, slug: str) -> list[str]:
    """Les cibles des objets de l'application (et des accès MCP des personnes) qui
    désignent ce secret. Un objet dont la cible ne se lit pas (adresse vide, moteur
    inconnu) n'en donne aucune : le secret partagé ne partira pas vers lui."""
    found: list[list[str | None]] = []
    for usage in SECRET_USAGES:
        found.append(await _TABLE_TARGETS[(usage.table, usage.slug_column)](conn, slug))
    found.append(await _mcp_activations(conn, slug))
    return _merged(*found)


# Les déclarations des vues publiées (`user_id IS NULL`) qui citent l'un des secrets ($1),
# avec ce qu'il faut pour relire leur contenu dans la copie de la branche.
_CITING = f"""
    SELECT v.space_id, b.git_ref, f.path, c.blob,
           c.facts -> '{FACT}' ->> 'secret' AS secret
    FROM doc_index_view v
    JOIN space_branches b ON b.id = v.branch_id
    JOIN doc_index_file f ON f.view_id = v.id
    JOIN doc_index_content c ON c.id = f.content_id
    WHERE v.user_id IS NULL
      AND f.path LIKE '%/imports/%.yaml'
      AND c.facts -> '{FACT}' ->> 'secret' = ANY($1::text[])
    ORDER BY v.space_id, b.git_ref, f.path
"""  # noqa: S608 — FACT est une constante du code, jamais une saisie


def _declaration_targets(path: str, data: bytes, category: str) -> list[str | None] | None:
    """Les cibles du secret d'une déclaration d'import ; None si elle ne se lit pas."""
    place = declaration_place(path)
    if place is None:
        return None
    try:
        decl = parse_declaration(place[2], data.decode("utf-8"))
        if decl.format not in API_FORMATS or decl.request is None:
            return None
        request = (
            parse_graphql_request(decl.request)
            if decl.format == GRAPHQL
            else parse_request(decl.request)
        )
        return import_secret_targets(category, request.url, parse_auth(decl.auth))
    except (ImportsError, RestRequestError, UnicodeDecodeError):
        return None


async def db_import_targets(
    conn: asyncpg.Connection, categories: dict[str, str], workdir_root: Path
) -> dict[str, list[str]]:
    """Slug → les cibles des imports publiés qui citent ce secret (`categories` : slug →
    catégorie du secret, qui dit où il part). Les déclarations sont relues dans la copie
    locale de leur branche, par empreinte, sans aucun appel à la forge. Une déclaration
    illisible (copie absente, fichier introuvable) est nommée au journal : l'administrateur
    pose alors la cible lui-même."""
    if not categories:
        return {}
    rows = await conn.fetch(_CITING, list(categories))
    found: dict[str, list[str | None]] = {}
    by_copy: dict[tuple[uuid.UUID, str], list[asyncpg.Record]] = {}
    for row in rows:
        by_copy.setdefault((row["space_id"], row["git_ref"]), []).append(row)
    for (space_id, git_ref), cited in by_copy.items():
        copy = workdir_root / str(space_id) / git_ref.replace("/", "~")
        contents: dict[str, bytes] = {}
        if (copy / ".git").exists():
            contents = await blob_reader(copy, dict(os.environ))([r["blob"] for r in cited])
        for row in cited:
            data = contents.get(row["blob"])
            targets = (
                _declaration_targets(row["path"], data, categories[row["secret"]])
                if data is not None
                else None
            )
            if targets is None:
                log.warning(
                    "secret_targets_import_unread",
                    secret=row["secret"],
                    space_id=str(space_id),
                    path=row["path"],
                )
                continue
            found.setdefault(row["secret"], []).extend(targets)
    return {slug: _merged(targets) for slug, targets in found.items()}


async def db_settle_secret_targets(
    conn: asyncpg.Connection, workdir_root: Path
) -> dict[str, list[str]]:
    """Pose, une fois, les cibles des secrets d'avant la migration 0140 (`allowed_targets`
    NULL) : celles de leurs usages pour un secret partagé, aucune pour les autres. Rend
    slug → cibles posées des secrets partagés, et les nomme au journal pour que
    l'administrateur les relise (un usage réglé avant la correction vers une adresse
    douteuse y apparaît). Idempotent : une liste posée n'est jamais recalculée."""
    rows = await conn.fetch(
        "SELECT slug, category, owner_id, shared FROM secrets "
        "WHERE allowed_targets IS NULL ORDER BY slug"
    )
    if not rows:
        return {}
    shared = {r["slug"]: r["category"] for r in rows if r["owner_id"] is None and r["shared"]}
    from_imports = await db_import_targets(conn, shared, workdir_root)
    settled: dict[str, list[str]] = {}
    async with conn.transaction():
        for row in rows:
            slug = row["slug"]
            targets: list[str] = []
            if slug in shared:
                targets = _merged(await db_usage_targets(conn, slug), from_imports.get(slug, []))
                settled[slug] = targets
            await conn.execute(
                "UPDATE secrets SET allowed_targets = $2::text[] "
                "WHERE slug = $1 AND allowed_targets IS NULL",
                slug,
                targets,
            )
    if settled:
        log.warning("secret_targets_settled", secrets=settled)
    return settled
