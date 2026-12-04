"""Paramétrage des inscriptions (epic « Inscription », ticket 1061cd69, Gael : « un
paramétrage dans l'application pour accepter les inscriptions avec la possibilité de
reset de mot de passe et possibilité de restreindre l'inscription à des domaines »).

Règles :
- « Accepter les inscriptions » et « Mot de passe oublié » ne s'activent que si le
  serveur de mail est activé : sans lui, le lien de confirmation ou de réinitialisation
  ne partirait jamais.
- Serveur désactivé ensuite, ou profil attribué supprimé : la fonction cesse d'être
  proposée (`offered`), le réglage reste enregistré et revient avec eux.
- La page de connexion ne reçoit que deux booléens, jamais les domaines permis (ils
  renseigneraient un attaquant).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

import asyncpg

from ossie_studio.mail.service import db_get_server

MIN_MINUTES = 10
MAX_MINUTES = 24 * 60
DEFAULT_MINUTES = 60
# Un nom de domaine : des étiquettes de lettres, chiffres et tirets séparées par des
# points, au moins un point. Pas de « @ », pas d'espace.
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")


@dataclass(frozen=True)
class SignupSettings:
    signup_enabled: bool = False
    allowed_domains: list[str] = field(default_factory=list)
    profile_id: uuid.UUID | None = None
    reset_enabled: bool = False
    link_minutes: int = DEFAULT_MINUTES
    # L'adresse de l'application vue par l'administrateur (liens des mails).
    app_url: str = ""
    # L'adresse publique (ticket 8d42cd94) ; vide : la configuration. Rangée dans cette
    # table, mais réglée sur la page Réglages > Paramètres depuis le 03/12/2026 (Gael) :
    # l'enregistrement des Inscriptions n'y touche plus (`db_save`), seul
    # `db_set_public_url` l'écrit.
    public_url: str = ""


async def db_get(conn: asyncpg.Connection) -> SignupSettings:
    row = await conn.fetchrow(
        "SELECT signup_enabled, allowed_domains, profile_id, reset_enabled, link_minutes, "
        "app_url, public_url FROM signup_settings WHERE id = 1"
    )
    if row is None:
        return SignupSettings()
    return SignupSettings(
        signup_enabled=row["signup_enabled"],
        allowed_domains=list(row["allowed_domains"]),
        profile_id=row["profile_id"],
        reset_enabled=row["reset_enabled"],
        link_minutes=row["link_minutes"],
        app_url=row["app_url"],
        public_url=row["public_url"],
    )


def normalized_domains(raw: list[str]) -> tuple[list[str], list[str]]:
    """Les domaines rangés (minuscules, sans « @ » de tête ni doublon, dans l'ordre saisi)
    et ceux qui sont refusés, tels que saisis."""
    kept: list[str] = []
    refused: list[str] = []
    for value in raw:
        domain = value.strip().lower().removeprefix("@")
        if not domain:
            continue
        if not _DOMAIN.match(domain):
            refused.append(value.strip())
        elif domain not in kept:
            kept.append(domain)
    return kept, refused


def domain_allowed(settings: SignupSettings, email: str) -> bool:
    """Le domaine d'une adresse est-il permis ? Liste vide : tous le sont. Un
    sous-domaine n'est permis que s'il est listé lui-même."""
    if not settings.allowed_domains:
        return True
    domain = email.rsplit("@", 1)[-1].strip().lower()
    return domain in settings.allowed_domains


async def check(
    conn: asyncpg.Connection, settings: SignupSettings, previous: SignupSettings
) -> list[str]:
    """Les refus nommés d'un réglage (codes de champ). « Serveur de mail requis » ne
    refuse que l'ACTIVATION : une fonction déjà active, suspendue parce que le serveur a
    été coupé, n'empêche pas de corriger un domaine ou une durée."""
    errors: list[str] = []
    if not MIN_MINUTES <= settings.link_minutes <= MAX_MINUTES:
        errors.append("signup_minutes_invalid")
    if settings.profile_id is not None:
        row = await conn.fetchrow(
            "SELECT is_admin FROM profiles WHERE id = $1", settings.profile_id
        )
        if row is None:
            errors.append("signup_profile_unknown")
        elif row["is_admin"]:
            errors.append("signup_profile_admin")
    if settings.signup_enabled and settings.profile_id is None:
        errors.append("signup_profile_required")
    turned_on = (settings.signup_enabled and not previous.signup_enabled) or (
        settings.reset_enabled and not previous.reset_enabled
    )
    if turned_on:
        server = await db_get_server(conn)
        if not server.enabled:
            errors.append("signup_mail_required")
    return errors


async def db_save(
    conn: asyncpg.Connection, settings: SignupSettings, user_id: uuid.UUID, app_url: str
) -> None:
    """`app_url` : l'adresse de l'application vue par l'administrateur qui enregistre,
    pour les liens envoyés par mail quand `public_base_url` n'est pas configurée."""
    await conn.execute(
        "INSERT INTO signup_settings (id, signup_enabled, allowed_domains, profile_id, "
        "reset_enabled, link_minutes, updated_by, updated_at, app_url) "
        "VALUES (1, $1, $2, $3, $4, $5, $6, now(), $7) ON CONFLICT (id) DO UPDATE SET "
        "signup_enabled = $1, allowed_domains = $2, profile_id = $3, reset_enabled = $4, "
        "link_minutes = $5, updated_by = $6, updated_at = now(), "
        "app_url = COALESCE(NULLIF($7, ''), signup_settings.app_url)",
        settings.signup_enabled,
        settings.allowed_domains,
        settings.profile_id,
        settings.reset_enabled,
        settings.link_minutes,
        user_id,
        app_url,
    )


async def db_set_public_url(conn: asyncpg.Connection, value: str, user_id: uuid.UUID) -> None:
    """L'adresse publique réglée sur la page Paramètres ; vide : la configuration.
    La ligne unique est créée au besoin, avec les valeurs par défaut des Inscriptions."""
    await conn.execute(
        "INSERT INTO signup_settings (id, public_url, updated_by, updated_at) "
        "VALUES (1, $1, $2, now()) ON CONFLICT (id) DO UPDATE SET public_url = $1",
        value,
        user_id,
    )


@dataclass(frozen=True)
class Offered:
    """Ce que la page de connexion propose : rien d'autre ne sort sans être connecté."""

    signup: bool
    reset: bool
    # Pourquoi l'inscription est suspendue alors qu'elle est acceptée (page de réglage).
    suspended: str | None = None


async def offered(
    conn: asyncpg.Connection,
    settings: SignupSettings | None = None,
    public_base_url: str = "",
    *,
    need_url: bool = True,
) -> Offered:
    """Ce qui est proposé. Sans adresse de l'application connue (`public_base_url` non
    configurée et réglage jamais enregistré depuis le navigateur d'un administrateur),
    les liens des mails seraient incomplets : rien n'est proposé (`suspended = "url"`).
    `need_url=False` : la confirmation d'un lien déjà reçu n'en a pas besoin."""
    settings = settings or await db_get(conn)
    mail = (await db_get_server(conn)).enabled
    has_url = bool(public_base_url.strip() or settings.app_url) or not need_url
    wanted = settings.signup_enabled or settings.reset_enabled
    suspended = None
    if wanted and not mail:
        suspended = "mail"
    elif settings.signup_enabled and settings.profile_id is None:
        suspended = "profile"
    elif wanted and not has_url:
        suspended = "url"
    return Offered(
        signup=settings.signup_enabled and mail and settings.profile_id is not None and has_url,
        reset=settings.reset_enabled and mail and has_url,
        suspended=suspended,
    )


async def db_heal_app_url(conn: asyncpg.Connection, app_url: str) -> None:
    """Pose l'adresse de l'application si elle manque encore (réglage enregistré avant
    qu'on la relève) : appelée quand un administrateur ouvre la page."""
    if app_url:
        await conn.execute(
            "UPDATE signup_settings SET app_url = $1 WHERE id = 1 AND app_url = ''", app_url
        )
