"""Lecture en base des droits par genre (ticket e33f145d) : les profils d'une personne,
avec leur réglage `kind_rights` (migration 0082), combinés par `authz.kind_rights`.

Mêmes profils que `service.load_capabilities` : le profil personnel, ceux de ses équipes
et, dans un espace, ceux de ses équipes rattachées à cet espace. Le réglage est stocké sur
le profil (il n'existe pas de « profil d'équipe » distinct dans le modèle), mais il ne
vaut que lorsque le profil est porté par une **équipe** (son profil, ou celui d'un
rattachement à l'espace) : décision de Gael du 06/12/2026. Comme profil personnel, seules
ses capacités comptent.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import asyncpg

from ossie_studio.authz.catalog import SPACE_SCOPED
from ossie_studio.authz.diagram_types import DIAGRAM_TYPES
from ossie_studio.authz.kind_rights import (
    ASSET,
    DATASET,
    DIAGRAM,
    DOMAIN,
    GENRES,
    KindRights,
    ProfileGrant,
    diagram_kind,
)
from ossie_studio.models import User

_GLOBAL_ROWS = (
    # Profil personnel : ses capacités, jamais son réglage par genre (Gael, 06/12/2026 :
    # « les droits par type ne vivent que dans les profils d'équipe »). Le même profil,
    # porté par une équipe, applique son réglage (ligne suivante).
    "SELECT p.is_admin, p.capabilities, '{}'::jsonb AS kind_rights FROM profiles p "
    "WHERE p.id = $1 "
    "UNION ALL "
    "SELECT p.is_admin, p.capabilities, p.kind_rights FROM user_teams ut "
    "JOIN teams t ON t.id = ut.team_id "
    "JOIN profiles p ON p.id = t.profile_id "
    "WHERE ut.user_id = $2"
)
_SPACE_ROWS = (
    "SELECT p.is_admin, p.capabilities, p.kind_rights FROM space_team_profiles stp "
    "JOIN user_teams ut ON ut.team_id = stp.team_id "
    "JOIN profiles p ON p.id = stp.profile_id "
    "WHERE ut.user_id = $1 AND stp.space_id = $2"
)


def parse_kind_rights(value: Any) -> dict[str, tuple[str, ...]]:
    """La colonne jsonb telle que la rend asyncpg (texte sans codec, ou objet)."""
    data = json.loads(value) if isinstance(value, str) else value
    if not isinstance(data, dict):
        return {}
    return {str(k): tuple(str(a) for a in v) for k, v in data.items() if isinstance(v, list)}


def _global_grant(row: asyncpg.Record) -> ProfileGrant:
    return ProfileGrant(
        frozenset(row["capabilities"] or []),
        parse_kind_rights(row["kind_rights"]),
        is_admin=bool(row["is_admin"]),
    )


def _space_grant(row: asyncpg.Record) -> ProfileGrant:
    # Comme `service._scoped` : un rattachement ne donne que des capacités déclinables par
    # espace ; un profil administrateur rattaché les vaut toutes, sur cet espace seulement
    # (pas `is_admin`, qui permettrait aussi les genres d'un repli global).
    if row["is_admin"]:
        return ProfileGrant(SPACE_SCOPED, {})
    caps = frozenset(row["capabilities"] or []) & SPACE_SCOPED
    return ProfileGrant(caps, parse_kind_rights(row["kind_rights"]))


async def load_kind_rights(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID | None = None
) -> KindRights:
    """Les droits par genre d'une personne, relus à chaque requête (jamais figés en
    session), comme ses capacités : un profil modifié vaut dès la requête suivante."""
    rows = await conn.fetch(_GLOBAL_ROWS, user.profile_id, user.id)
    grants = [_global_grant(r) for r in rows]
    if space_id is not None:
        grants += [_space_grant(r) for r in await conn.fetch(_SPACE_ROWS, user.id, space_id)]
    return KindRights(tuple(grants))


# Les lignes des genres non typés (ticket 6aee9bd6) : une seule ligne, la clé est le genre.
_UNTYPED_LABELS = {DOMAIN: "Domaine", DATASET: "Dataset", ASSET: "Asset de curation"}


def fixed_kind_rows() -> dict[str, list[dict[str, Any]]]:
    """Les lignes de la grille qui ne dépendent pas des espaces : domaine, dataset, asset,
    et un type de diagramme par entrée du registre `DIAGRAM_TYPES`, lu à chaque appel —
    un type enregistré apparaît dans la grille sans toucher à l'écran (critère 7).
    `actions` : celles qui ont un geste pour ce type ; `fallback` : son repli quand il
    n'est pas celui du genre (l'écran montre ce que donnent les capacités)."""
    rows: dict[str, list[dict[str, Any]]] = {
        genre: [{"kind": genre, "label": label, "spaces": []}]
        for genre, label in _UNTYPED_LABELS.items()
    }
    genre = GENRES[DIAGRAM]
    rows[DIAGRAM] = [
        {
            "kind": diagram_kind(d.slug),
            "label": d.label,
            "spaces": [],
            "actions": [a for a in genre.actions if a in d.actions],
            "fallback": {a: d.capability for a in genre.actions},
        }
        for d in DIAGRAM_TYPES.values()
    ]
    return rows


async def db_known_carto_types(conn: asyncpg.Connection) -> list[dict[str, Any]]:
    """Les types de cartographie des branches publiées de tous les espaces, lus dans
    l'index des documents (un cache de Git) : la grille de l'écran des profils, qui est
    global alors que les types vivent dans chaque espace. Un même slug dans deux espaces
    est une seule ligne (le réglage vise le slug) ; `spaces` dit où il existe."""
    rows = await conn.fetch(
        "SELECT DISTINCT d -> 'identity' ->> 'slug' AS slug, d ->> 'name' AS title, "
        "d -> 'fields' ->> 'archimate' AS archimate, s.name AS space "
        "FROM doc_index_view v "
        "JOIN git_spaces s ON s.id = v.space_id "
        "JOIN doc_index_file f ON f.view_id = v.id "
        "JOIN doc_index_content c ON c.id = f.content_id "
        "CROSS JOIN LATERAL jsonb_array_elements(c.documents) d "
        "WHERE v.user_id IS NULL AND f.path LIKE 'cartographie/types/%' "
        "AND d ->> 'document_type' = 'carto_type' "
        "ORDER BY slug, space"
    )
    by_slug: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not row["slug"]:
            continue
        item = by_slug.setdefault(
            row["slug"],
            {
                "slug": row["slug"],
                "title": row["title"] or row["slug"],
                "archimate": "",
                "spaces": [],
            },
        )
        item["archimate"] = item["archimate"] or (row["archimate"] or "")
        if row["space"] not in item["spaces"]:
            item["spaces"].append(row["space"])
    return list(by_slug.values())
