"""Paramétrage des inscriptions (epic « Inscription », ticket 1061cd69, Gael : « un
paramétrage dans l'application pour accepter les inscriptions avec la possibilité de
reset de mot de passe et possibilité de restreindre l'inscription à des domaines »).

Règles :
- « Accepter les inscriptions » et « Mot de passe oublié » ne s'activent que si le
  serveur de mail est activé : sans lui, le lien de confirmation ou de réinitialisation
  ne partirait jamais.
- Serveur désactivé ensuite, ou profil attribué supprimé : la fonction cesse d'être
  proposée (`offered`), le réglage reste enregistré et revient avec eux.
- Les liens des mails ne mènent qu'à l'adresse publique réglée (page Paramètres, par un
  administrateur, sinon PUBLIC_BASE_URL) : sans elle, rien n'est proposé. Elle n'est
  jamais relevée dans un en-tête de la requête (`Origin`, `Referer`, `Host`), qu'un
  compte de réglages fixait à son gré pour détourner les liens et leurs jetons.
- La page de connexion ne reçoit que deux booléens, jamais les domaines des
  configurations d'inscription (ils renseigneraient un attaquant).
- L'enregistrement (`db_save`) ne fait pas naître de comptes plus puissants que son auteur
  (`resolve_own_rights_refusal`, module `signup/own_rights.py`).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

import asyncpg
import structlog

from ossie_studio.mail.service import db_get_server
from ossie_studio.models import User
from ossie_studio.profiles.service import is_admin
from ossie_studio.signup.own_rights import OwnRightsError, resolve_given_refusal

log = structlog.get_logger(__name__)

MIN_MINUTES = 10
MAX_MINUTES = 24 * 60
DEFAULT_MINUTES = 60
# Un nom de domaine : des étiquettes de lettres, chiffres et tirets séparées par des
# points, au moins un point. Pas de « @ », pas d'espace.
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")


@dataclass(frozen=True)
class SignupSettings:
    signup_enabled: bool = False
    # « Domaines permis » n'est plus ici : absorbé par les configurations d'inscription
    # (ticket 572f1c2e, `signup/configs.py`) ; la colonne reste en base, inutilisée.
    profile_id: uuid.UUID | None = None
    reset_enabled: bool = False
    link_minutes: int = DEFAULT_MINUTES
    # « L'adresse de l'application vue par l'administrateur » (`app_url`, relevée dans
    # l'en-tête `Origin` ou `Referer`) n'est plus ici : un compte de réglages y mettait la
    # sienne, et les liens des mails partaient chez lui. La colonne reste en base,
    # inutilisée.
    # L'adresse publique (ticket 8d42cd94) ; vide : la configuration. Rangée dans cette
    # table, mais réglée sur la page Réglages > Paramètres depuis le 03/12/2026 (Gael) :
    # l'enregistrement des Inscriptions n'y touche plus (`db_save`), seul
    # `db_set_public_url` l'écrit.
    public_url: str = ""


async def db_get(conn: asyncpg.Connection) -> SignupSettings:
    row = await conn.fetchrow(
        "SELECT signup_enabled, profile_id, reset_enabled, link_minutes, "
        "public_url FROM signup_settings WHERE id = 1"
    )
    if row is None:
        return SignupSettings()
    return SignupSettings(
        signup_enabled=row["signup_enabled"],
        profile_id=row["profile_id"],
        reset_enabled=row["reset_enabled"],
        link_minutes=row["link_minutes"],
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


async def resolve_own_rights_refusal(
    conn: asyncpg.Connection, author: User, settings: SignupSettings, previous: SignupSettings
) -> str | None:
    """Pourquoi `author` ne peut pas enregistrer ces réglages à la place de `previous`, ou
    None : ils feraient naître des comptes plus puissants que lui (`signup/own_rights.py`).

    Le « Profil attribué » est donné à chaque compte inscrit : la même règle que les
    configurations d'inscription (ticket fe7a46f9) s'applique. Seul un profil **nouveau ou
    changé** est vérifié : celui qu'un administrateur a fixé, laissé tel quel, ne donne
    rien de plus et n'empêche pas de corriger le reste de la page, ni de fermer les
    inscriptions.

    Sauf pour **rouvrir** les inscriptions : c'est alors l'auteur qui fait naître des
    comptes (ticket H2, décision de Gael du 20/12/2026). Il doit pouvoir donner le profil
    attribué, et aussi l'équipe ou le profil de **chaque configuration en place** (ticket
    6f6c2eb4) : un compte inscrit reçoit ce que donne sa configuration, pas seulement le
    profil attribué. L'administrateur n'est pas concerné."""
    if await is_admin(conn, author):
        return None
    reopening = settings.signup_enabled and not previous.signup_enabled
    chosen = settings.profile_id
    if chosen is not None and (chosen != previous.profile_id or reopening):
        refusal = await resolve_given_refusal(conn, author, profile_id=chosen)
        if refusal is not None:
            log.warning(
                "signup_profile_refused", reason=refusal, profile=str(chosen), author=author.email
            )
            return refusal
    if not reopening:
        return None
    in_place = await conn.fetch(
        "SELECT team_id, profile_id FROM signup_configs ORDER BY position, created_at"
    )
    for config in in_place:
        refusal = await resolve_given_refusal(
            conn, author, team_id=config["team_id"], profile_id=config["profile_id"]
        )
        if refusal is not None:
            log.warning(
                "signup_config_refused",
                reason=refusal,
                team=str(config["team_id"]) if config["team_id"] else None,
                profile=str(config["profile_id"]) if config["profile_id"] else None,
                author=author.email,
            )
            return refusal
    return None


async def db_save(conn: asyncpg.Connection, settings: SignupSettings, author: User) -> None:
    """Les réglages de la page Inscriptions ; l'adresse publique n'en fait pas partie
    (`db_set_public_url`). À appeler dans la transaction de l'audit.

    Lève `OwnRightsError`, sans rien écrire, quand ces réglages feraient naître des comptes
    plus puissants que `author` (`resolve_own_rights_refusal`). Les réglages en place sont
    relus ici : la règle ne dépend pas de ce que l'appelant a lu avant."""
    refusal = await resolve_own_rights_refusal(conn, author, settings, await db_get(conn))
    if refusal is not None:
        raise OwnRightsError(refusal)
    await conn.execute(
        "INSERT INTO signup_settings (id, signup_enabled, profile_id, "
        "reset_enabled, link_minutes, updated_by, updated_at) "
        "VALUES (1, $1, $2, $3, $4, $5, now()) ON CONFLICT (id) DO UPDATE SET "
        "signup_enabled = $1, profile_id = $2, reset_enabled = $3, "
        "link_minutes = $4, updated_by = $5, updated_at = now()",
        settings.signup_enabled,
        settings.profile_id,
        settings.reset_enabled,
        settings.link_minutes,
        author.id,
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
    """Ce qui est proposé. Sans adresse publique (`public_base_url` : celle de la page
    Paramètres, sinon PUBLIC_BASE_URL), les liens des mails n'auraient pas d'adresse sûre :
    rien n'est proposé (`suspended = "url"`) plutôt que de la deviner d'après la requête.
    `need_url=False` : la confirmation d'un lien déjà reçu n'en a pas besoin."""
    settings = settings or await db_get(conn)
    mail = (await db_get_server(conn)).enabled
    has_url = bool(public_base_url.strip()) or not need_url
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
