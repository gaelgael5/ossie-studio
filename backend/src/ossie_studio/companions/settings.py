"""Réglage des compagnons au niveau de l'application (back-office, ticket b4ebfb45).

Ce qu'il faut régler dépend de ce que le compagnon déclare au catalogue
(`app_requires`), pas de son identité : le back-office ne connaît pas Copilot en
particulier. Un compagnon ne s'accepte que réglage complet.

Deux réglages de conversation valent pour tous les compagnons (ticket b44dd67c, Gael le
11/12/2026 : « paramétrages dans le compagnon ») : le délai sans activité au-delà duquel
un tour figé se termine, et le nombre de messages qui peuvent attendre leur tour. Sans
ligne enregistrée, ou enregistrés avant eux, ils valent leur défaut.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from ossie_studio.companions.catalog import CATALOG, Companion
from ossie_studio.forges.github_copilot import GITHUB_WEB
from ossie_studio.secretstore.service import db_get_secret
from ossie_studio.secretstore.targets import http_target

GITHUB_OAUTH_CATEGORY = "github_oauth"

# Où part le secret d'application d'un compagnon, selon ce qu'il déclare au catalogue
# (`app_requires`) : la cible de ce secret s'il est partagé (faille H4,
# `secretstore/targets.py`). L'application OAuth GitHub échange ses codes chez GitHub.
APP_SECRET_DESTINATIONS: dict[str, str] = {"github_oauth_app": GITHUB_WEB}


def app_secret_target(companion_id: str) -> str | None:
    """La cible du secret d'application du compagnon `companion_id` ; None s'il n'est pas
    au catalogue ou n'en déclare pas (un secret partagé n'y part alors pas)."""
    for companion in CATALOG:
        if companion.id != companion_id:
            continue
        for requirement in companion.app_requires:
            if requirement in APP_SECRET_DESTINATIONS:
                return http_target(APP_SECRET_DESTINATIONS[requirement])
    return None


# Champs manquants, nommés pour l'écran (clés i18n `fields.companion_<champ>_required`).
FIELD_CLIENT_ID = "companion_client_id_required"
FIELD_CLIENT_SECRET = "companion_client_secret_required"  # noqa: S105 — nom de champ
# Réglages de conversation hors de leurs bornes (clés `fields.*`, avec les bornes).
FIELD_TURN_IDLE = "companion_turn_idle_minutes_invalid"
FIELD_QUEUE_MAX = "companion_queue_max_invalid"


@dataclass(frozen=True)
class Bounds:
    """Bornes d'un réglage numérique, et sa valeur sans réglage."""

    low: int
    high: int
    default: int

    def holds(self, value: int) -> bool:
        return self.low <= value <= self.high

    def payload(self) -> dict[str, int]:
        return {"min": self.low, "max": self.high, "default": self.default}


# Délai sans activité d'un tour, en minutes (ticket b44dd67c). Une minute au moins : en
# deçà, un modèle qui réfléchit avant son premier mot serait coupé ; une heure au plus :
# au-delà, un tour figé bloquerait la file plus longtemps qu'on ne l'attend.
TURN_IDLE_MINUTES = Bounds(low=1, high=60, default=10)
# Messages en attente au plus, en plus du tour en cours (critère 9 du ticket b44dd67c).
# Dix au plus : au-delà, ce n'est plus une conversation, et la file ferait partir des
# demandes que la personne a peut-être oubliées.
QUEUE_MAX = Bounds(low=1, high=10, default=3)


@dataclass(frozen=True)
class CompanionSettings:
    companion_id: str
    client_id: str = ""
    secret_slug: str | None = None
    turn_idle_minutes: int = TURN_IDLE_MINUTES.default
    queue_max: int = QUEUE_MAX.default


def invalid_turn_fields(turn_idle_minutes: int, queue_max: int) -> list[str]:
    """Les réglages de conversation hors de leurs bornes (clés `fields.*`) ; vide : bons."""
    invalid: list[str] = []
    if not TURN_IDLE_MINUTES.holds(turn_idle_minutes):
        invalid.append(FIELD_TURN_IDLE)
    if not QUEUE_MAX.holds(queue_max):
        invalid.append(FIELD_QUEUE_MAX)
    return invalid


async def db_get_settings(conn: asyncpg.Connection, companion_id: str) -> CompanionSettings:
    row = await conn.fetchrow(
        "SELECT client_id, secret_slug, turn_idle_minutes, queue_max "
        "FROM companion_settings WHERE companion_id = $1",
        companion_id,
    )
    if row is None:
        return CompanionSettings(companion_id)
    return CompanionSettings(
        companion_id,
        row["client_id"],
        row["secret_slug"],
        row["turn_idle_minutes"],
        row["queue_max"],
    )


async def db_save_settings(
    conn: asyncpg.Connection, settings: CompanionSettings, by: uuid.UUID
) -> None:
    await conn.execute(
        "INSERT INTO companion_settings "
        "(companion_id, client_id, secret_slug, turn_idle_minutes, queue_max, updated_by) "
        "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (companion_id) DO UPDATE SET "
        "client_id = EXCLUDED.client_id, secret_slug = EXCLUDED.secret_slug, "
        "turn_idle_minutes = EXCLUDED.turn_idle_minutes, queue_max = EXCLUDED.queue_max, "
        "updated_by = EXCLUDED.updated_by, updated_at = now()",
        settings.companion_id,
        settings.client_id,
        settings.secret_slug,
        settings.turn_idle_minutes,
        settings.queue_max,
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
