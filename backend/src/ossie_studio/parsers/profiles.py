"""Profils de parsing : des parseurs de code regroupés sous un nom, choisis par une
source Git (Gael, 08/12/2026 : « Le nombre de parseurs est encore trop grand. Dans les
réglages on va ajouter la possibilité de faire des profils de parsing en les regroupant.
Un item peut faire partie de plusieurs profils. »).

La source **suit** son profil (décision de Gael) : son manifeste porte
`parsing_profile: <slug>` et la liste des parseurs est relue ici à chaque collecte. Un
réglage de l'application, en base (`parsing_profiles`), commun à tous les espaces.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.parsers.registry import conflicting_glob, unknown_code_parseur

_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@dataclass(frozen=True)
class ParsingProfile:
    slug: str
    label: str
    parsers: tuple[str, ...]

    def payload(self) -> dict[str, Any]:
        return {"slug": self.slug, "label": self.label, "parsers": list(self.parsers)}


class ProfileError(Exception):
    """Refus nommé : le code d'erreur de l'API, son statut et ses paramètres."""

    def __init__(self, code: str, status: int, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail


def check_profile(slug: str, label: str, parsers: list[str]) -> tuple[str, tuple[str, ...]]:
    """Le libellé nettoyé et les parseurs dédoublonnés (ordre gardé), ou un refus : slug
    ou libellé invalide, aucun parseur, parseur inconnu, deux parseurs qui se disputent
    un motif — les mêmes règles qu'une source Git, puisque la source les reprend telles
    quelles."""
    fields = []
    # `fullmatch`, pas `match` (ticket 8ac28bd1, comme 9f2c134d) : le `$` accepte un saut
    # de ligne final, « java\n » devenait une clé de profil en base.
    if not _SLUG.fullmatch(slug):
        fields.append("slug_invalid")
    if not label.strip():
        fields.append("label_required")
    chosen = tuple(dict.fromkeys(p for p in parsers if p))
    if not chosen:
        fields.append("parsers_required")
    if fields:
        raise ProfileError("invalid_request", 400, fields=fields)
    unknown = unknown_code_parseur(list(chosen))
    if unknown is not None:
        raise ProfileError("parseur_unknown", 400, id=unknown)
    conflict = conflicting_glob(list(chosen))
    if conflict is not None:
        raise ProfileError("parseur_conflict", 400, pattern=conflict)
    return label.strip(), chosen


def _row(row: asyncpg.Record) -> ParsingProfile:
    return ParsingProfile(row["slug"], row["label"], tuple(row["parsers"]))


async def db_list_profiles(conn: asyncpg.Connection) -> list[ParsingProfile]:
    rows = await conn.fetch("SELECT slug, label, parsers FROM parsing_profiles")
    # Tri par libellé côté Python : l'ordre ne dépend pas de la collation de la base.
    return sorted((_row(r) for r in rows), key=lambda p: (p.label.casefold(), p.slug))


async def db_get_profile(conn: asyncpg.Connection, slug: str) -> ParsingProfile | None:
    row = await conn.fetchrow(
        "SELECT slug, label, parsers FROM parsing_profiles WHERE slug = $1", slug
    )
    return _row(row) if row else None


async def db_create_profile(
    conn: asyncpg.Connection, slug: str, label: str, parsers: list[str]
) -> ParsingProfile:
    clean_label, chosen = check_profile(slug, label, parsers)
    row = await conn.fetchrow(
        "INSERT INTO parsing_profiles (slug, label, parsers) VALUES ($1, $2, $3) "
        "ON CONFLICT (slug) DO NOTHING RETURNING slug, label, parsers",
        slug,
        clean_label,
        list(chosen),
    )
    if row is None:
        raise ProfileError("parsing_profile_exists", 409, slug=slug)
    return _row(row)


async def db_update_profile(
    conn: asyncpg.Connection, slug: str, label: str, parsers: list[str]
) -> ParsingProfile:
    clean_label, chosen = check_profile(slug, label, parsers)
    row = await conn.fetchrow(
        "UPDATE parsing_profiles SET label = $2, parsers = $3, updated_at = now() "
        "WHERE slug = $1 RETURNING slug, label, parsers",
        slug,
        clean_label,
        list(chosen),
    )
    if row is None:
        raise ProfileError("parsing_profile_not_found", 404, slug=slug)
    return _row(row)


async def db_delete_profile(conn: asyncpg.Connection, slug: str) -> None:
    # Les sources qui le suivent sont dans les dépôts des espaces, hors de portée d'une
    # requête : elles ne sont pas cherchées ici. Leur prochaine collecte est refusée en
    # nommant le profil manquant (`resolve_source_parsers`), et leur fiche le signale.
    done = await conn.execute("DELETE FROM parsing_profiles WHERE slug = $1", slug)
    if done.endswith(" 0"):
        raise ProfileError("parsing_profile_not_found", 404, slug=slug)


async def resolve_source_parsers(
    conn: asyncpg.Connection, parameters: dict[str, Any]
) -> list[str] | None:
    """Les parseurs d'une source Git : ceux de son profil s'il en suit un, sinon sa liste
    propre (manifestes d'avant les profils). Profil introuvable : refus nommé — surtout
    pas « tous les parseurs », ce que vaudrait une liste vide pour la collecte."""
    slug = parameters.get("parsing_profile")
    if isinstance(slug, str) and slug:
        profile = await db_get_profile(conn, slug)
        if profile is None:
            raise ProfileError("parsing_profile_not_found", 404, slug=slug)
        return list(profile.parsers)
    value = parameters.get("parsers")
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    return None


def effective_parsers(
    profiles: dict[str, ParsingProfile], parameters: dict[str, Any]
) -> list[str] | None:
    """Comme `resolve_source_parsers`, sur des profils déjà lus (une liste de sources) :
    profil introuvable → liste vide, que l'écran signale."""
    slug = parameters.get("parsing_profile")
    if isinstance(slug, str) and slug:
        found = profiles.get(slug)
        return list(found.parsers) if found else []
    value = parameters.get("parsers")
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    return None
