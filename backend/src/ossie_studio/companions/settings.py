"""Réglage des compagnons au niveau de l'application (back-office, ticket b4ebfb45).

Ce qu'il faut régler dépend de ce que le compagnon déclare au catalogue
(`app_requires`), pas de son identité : le back-office ne connaît pas Copilot en
particulier. Un compagnon ne s'accepte que réglage complet.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from ossie_studio.companions.catalog import Companion
from ossie_studio.secretstore.service import db_get_secret

GITHUB_OAUTH_CATEGORY = "github_oauth"

# Champs manquants, nommés pour l'écran (clés i18n `fields.companion_<champ>_required`).
FIELD_CLIENT_ID = "companion_client_id_required"
FIELD_CLIENT_SECRET = "companion_client_secret_required"  # noqa: S105 — nom de champ


@dataclass(frozen=True)
class CompanionSettings:
    companion_id: str
    client_id: str = ""
    secret_slug: str | None = None


async def db_get_settings(conn: asyncpg.Connection, companion_id: str) -> CompanionSettings:
    row = await conn.fetchrow(
        "SELECT client_id, secret_slug FROM companion_settings WHERE companion_id = $1",
        companion_id,
    )
    if row is None:
        return CompanionSettings(companion_id)
    return CompanionSettings(companion_id, row["client_id"], row["secret_slug"])


async def db_save_settings(
    conn: asyncpg.Connection, settings: CompanionSettings, by: uuid.UUID
) -> None:
    await conn.execute(
        "INSERT INTO companion_settings (companion_id, client_id, secret_slug, updated_by) "
        "VALUES ($1, $2, $3, $4) ON CONFLICT (companion_id) DO UPDATE SET "
        "client_id = EXCLUDED.client_id, secret_slug = EXCLUDED.secret_slug, "
        "updated_by = EXCLUDED.updated_by, updated_at = now()",
        settings.companion_id,
        settings.client_id,
        settings.secret_slug,
        by,
    )


async def db_list_accepted(conn: asyncpg.Connection) -> set[str]:
    rows = await conn.fetch("SELECT companion_id FROM companion_acceptances")
    return {r["companion_id"] for r in rows}


async def resolve_missing_fields(
    conn: asyncpg.Connection, companion: Companion, settings: CompanionSettings
) -> list[str]:
    """Ce qui manque pour que le compagnon fonctionne ; vide = réglage complet.
    Un secret désigné mais disparu, ou d'une autre catégorie, compte comme absent."""
    missing: list[str] = []
    if "github_oauth_app" in companion.app_requires:
        if not settings.client_id.strip():
            missing.append(FIELD_CLIENT_ID)
        secret = await db_get_secret(conn, settings.secret_slug) if settings.secret_slug else None
        if secret is None or secret.category != GITHUB_OAUTH_CATEGORY:
            missing.append(FIELD_CLIENT_SECRET)
    return missing
