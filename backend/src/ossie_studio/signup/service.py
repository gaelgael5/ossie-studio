"""Inscription et mot de passe oublié (epic « Inscription », tickets e932a493 et cdd479c6).

Décisions de Gael (01/12) :
- l'adresse est confirmée par un lien reçu par mail avant toute création de compte
  (sans quoi la restriction par domaine ne protège rien) ;
- une adresse qui a déjà un compte reçoit un mail « compte existant » ; un compte OIDC
  qui demande « mot de passe oublié » reçoit un mail « connectez-vous par votre
  fournisseur d'identité ».

Règles de sécurité :
- aucune réponse ne révèle si une adresse a un compte : même message, même durée (le
  hachage du mot de passe est calculé dans tous les cas) ;
- le jeton du lien n'est rangé que par son empreinte, sert une fois, expire ;
- les demandes sont limitées par adresse et par adresse IP sur une courte durée, y
  compris pour les adresses déjà prises (pas d'inondation de mails) ;
- l'arrivée (configurations d'inscription, ticket 572f1c2e) est contrôlée à la demande ET
  à la confirmation (le réglage a pu changer).
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import asyncpg
import structlog

from ossie_studio.auth.sessions import db_revoke_user_access
from ossie_studio.crypto import CryptoService
from ossie_studio.mail import service as mail
from ossie_studio.mail.service import HttpFactory, MailError
from ossie_studio.models import ROLE_USER
from ossie_studio.security import hash_password, waste_time_like_a_verification
from ossie_studio.signup import arrival as signup_arrival
from ossie_studio.signup import settings as signup_settings
from ossie_studio.users.emails import db_find_users_by_email, stored_email
from ossie_studio.users.service import search_key

log = structlog.get_logger(__name__)

SIGNUP = "signup"
RESET = "reset"
# Limitation : au plus tant de demandes sur la fenêtre, par adresse et par IP.
WINDOW = timedelta(minutes=15)
MAX_PER_EMAIL = 3
MAX_PER_IP = 10
CONFIRM_PATH = "/inscription/confirmer"
RESET_PATH = "/mot-de-passe/nouveau"
LOGIN_PATH = "/login"


class SignupError(Exception):
    """Refus nommé ; `code` devient `signup_<code>` côté API."""

    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _language(value: str) -> str:
    return value if value in mail.LANGUAGES else mail.FALLBACK_LANGUAGE


def link_base(public_base_url: str) -> str:
    """L'adresse de l'application dans les liens : l'adresse publique seule (page
    Paramètres, réglée par un administrateur, sinon PUBLIC_BASE_URL). Jamais un en-tête de
    requête, même celui d'un compte connecté : qui choisit l'adresse reçoit les jetons des
    liens. Sans elle, l'inscription et le mot de passe oublié ne sont pas proposés
    (`signup_settings.offered`) : on n'arrive pas ici."""
    return (public_base_url or "").strip().rstrip("/")


async def _throttled(conn: asyncpg.Connection, kind: str, email: str, ip: str) -> bool:
    """Enregistre la demande et dit si elle dépasse la limite. Purge l'ancien."""
    since = datetime.now(UTC) - WINDOW
    await conn.execute("DELETE FROM account_requests WHERE created_at < $1", since)
    by_email = await conn.fetchval(
        "SELECT count(*) FROM account_requests WHERE kind = $1 AND lower(email) = lower($2) "
        "AND created_at >= $3",
        kind,
        email,
        since,
    )
    by_ip = await conn.fetchval(
        "SELECT count(*) FROM account_requests WHERE kind = $1 AND ip = $2 AND created_at >= $3",
        kind,
        ip,
        since,
    )
    await conn.execute(
        "INSERT INTO account_requests (kind, email, ip) VALUES ($1, $2, $3)", kind, email, ip
    )
    return int(by_email or 0) >= MAX_PER_EMAIL or (bool(ip) and int(by_ip or 0) >= MAX_PER_IP)


async def _existing(conn: asyncpg.Connection, email: str) -> asyncpg.Record | None:
    """Le compte de cette adresse, à la casse près : même règle que la connexion (ticket
    75931cee). Entre des doublons à la casse près, la saisie exacte, sinon le plus ancien —
    ici il suffit de savoir que l'adresse est prise, et à qui écrire."""
    rows = await db_find_users_by_email(conn, email)
    return rows[0] if rows else None


# Ticket 2cfe1aa6 : un lien utilisé, remplacé ou expiré n'est plus jamais relu, mais sa
# ligne porte l'adresse, le nom et l'empreinte du mot de passe. Supprimée passé ce délai
# (le ménage tourne toutes les 5 min) ; un lien encore valable n'est jamais touché.
TOKEN_RETENTION = timedelta(hours=1)


async def db_purge_account_tokens(conn: asyncpg.Connection) -> int:
    """Supprime les liens utilisés ou expirés depuis plus de `TOKEN_RETENTION` ; rend le
    nombre supprimé (jamais les adresses : rien de personnel ne sort d'ici)."""
    deleted = await conn.fetchval(
        "WITH gone AS (DELETE FROM account_tokens "
        "WHERE coalesce(used_at, expires_at) < now() - $1::interval "
        "OR expires_at < now() - $1::interval RETURNING 1) SELECT count(*) FROM gone",
        TOKEN_RETENTION,
    )
    return int(deleted or 0)


async def _new_token(
    conn: asyncpg.Connection,
    kind: str,
    email: str,
    minutes: int,
    *,
    user_id: uuid.UUID | None = None,
    display_name: str = "",
    password_hash: str | None = None,
    language: str = "fr",
) -> str:
    """Un jeton neuf ; les jetons encore valables du même genre pour la même adresse sont
    invalidés (seul le dernier lien marche)."""
    token = secrets.token_urlsafe(32)
    await conn.execute(
        "UPDATE account_tokens SET used_at = now() WHERE kind = $1 AND lower(email) = lower($2) "
        "AND used_at IS NULL",
        kind,
        email,
    )
    await conn.execute(
        "INSERT INTO account_tokens (kind, token_hash, email, user_id, display_name, "
        "password_hash, language, expires_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        kind,
        _hash(token),
        email,
        user_id,
        display_name,
        password_hash,
        language,
        datetime.now(UTC) + timedelta(minutes=minutes),
    )
    return token


@dataclass(frozen=True)
class Context:
    conn: asyncpg.Connection
    crypto: CryptoService
    http: HttpFactory
    public_base_url: str
    ip: str


# --- Inscription ---------------------------------------------------------------------------


async def request_signup(
    ctx: Context, email: str, display_name: str, password: str, language: str
) -> None:
    """Demande d'inscription (champs déjà validés). Adresse libre : mail de confirmation.
    Adresse déjà prise : mail « compte existant », même réponse. Refus nommés :
    `disabled`, `domain_refused`, `rate_limited`, `mail_failed`."""
    conn = ctx.conn
    found = await signup_settings.db_get(conn)
    if not (await signup_settings.offered(conn, found, ctx.public_base_url)).signup:
        raise SignupError("disabled", status=403)
    # L'adresse n'est pas encore confirmée, mais le compte ne sera créé qu'après sa
    # confirmation : elle est jugée comme vérifiée (`verified=True`).
    if await signup_arrival.db_resolve_arrival(conn, email, verified=True) is None:
        raise SignupError("domain_refused")
    if await _throttled(conn, SIGNUP, email, ctx.ip):
        log.warning("signup_rate_limited")
        raise SignupError("rate_limited", status=429)
    lang = _language(language)
    # Calculé dans tous les cas : la durée ne dit pas si l'adresse a un compte.
    password_hash = await asyncio.to_thread(hash_password, password)
    base = link_base(ctx.public_base_url)
    existing = await _existing(conn, email)
    try:
        if existing is not None:
            await mail.send(
                conn,
                ctx.crypto,
                ctx.http,
                str(existing["email"]),
                "compte-existant",
                _language(existing["language"] or lang),
                {
                    "oidc": existing["password_hash"] is None,
                    "lien_connexion": f"{base}{LOGIN_PATH}",
                },
            )
            log.info("signup_existing_account_notified")
            return
        token = await _new_token(
            conn,
            SIGNUP,
            email,
            found.link_minutes,
            display_name=display_name,
            password_hash=password_hash,
            language=lang,
        )
        await mail.send(
            conn,
            ctx.crypto,
            ctx.http,
            email,
            "confirmation-inscription",
            lang,
            {
                "nom": display_name or email,
                "lien": f"{base}{CONFIRM_PATH}?jeton={quote(token)}",
                "minutes": found.link_minutes,
            },
        )
    except MailError as exc:
        log.warning("signup_mail_failed", code=exc.code)
        raise SignupError("mail_failed", status=502) from None
    log.info("signup_requested")


async def confirm_signup(conn: asyncpg.Connection, token: str) -> uuid.UUID:
    """Crée le compte d'une demande confirmée, avec le profil attribué. Refus nommés :
    `token_invalid` (inconnu, utilisé ou expiré), `disabled`, `domain_refused`."""
    row = await conn.fetchrow(
        "SELECT id, email, display_name, password_hash, language FROM account_tokens "
        "WHERE kind = $1 AND token_hash = $2 AND used_at IS NULL AND expires_at > now()",
        SIGNUP,
        _hash(token),
    )
    if row is None:
        raise SignupError("token_invalid")
    found = await signup_settings.db_get(conn)
    if not (await signup_settings.offered(conn, found, need_url=False)).signup:
        raise SignupError("disabled", status=403)
    arrival = await signup_arrival.db_resolve_arrival(conn, row["email"], verified=True)
    if arrival is None:
        raise SignupError("domain_refused")
    async with conn.transaction():
        used = await conn.execute(
            "UPDATE account_tokens SET used_at = now() WHERE id = $1 AND used_at IS NULL", row["id"]
        )
        if used != "UPDATE 1":
            raise SignupError("token_invalid")
        # Un compte créé entre la demande et la confirmation (OIDC, autre lien) : pas
        # de second compte.
        if await _existing(conn, row["email"]) is not None:
            raise SignupError("token_invalid")
        try:
            user_id = await conn.fetchval(
                "INSERT INTO users (email, password_hash, role, profile_id, display_name, "
                "search_key, language) VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
                # En minuscules (ticket 75931cee) ; le jeton garde l'adresse saisie, à
                # laquelle le lien de confirmation est parti.
                stored_email(row["email"]),
                row["password_hash"],
                ROLE_USER,
                # Configuration à profil : ce profil ; sinon le « Profil attribué » de la page.
                arrival.profile_id or found.profile_id,
                row["display_name"],
                search_key(row["display_name"], row["email"]),
                row["language"],
            )
        except asyncpg.UniqueViolationError:
            # La base a tranché (index unique à la casse près, ticket 75931cee) : le compte
            # est né entre la lecture ci-dessus et cette écriture. Même réponse que si la
            # lecture l'avait vu, jamais une erreur 500 ; la transaction est annulée.
            raise SignupError("token_invalid") from None
        # Équipe de la configuration (tickets 462a6bf1, 572f1c2e) : dans la même
        # transaction que la création, donc jamais avant la confirmation de l'adresse.
        await signup_arrival.db_join_arrival_team(conn, user_id, arrival)
    log.info("signup_confirmed", user_id=str(user_id))
    assert isinstance(user_id, uuid.UUID)
    return user_id


# --- Mot de passe oublié -------------------------------------------------------------------


@dataclass(frozen=True)
class ResetMail:
    """Le mail d'une demande de réinitialisation, envoyé après la réponse (`send_reset_mail`)."""

    to: str
    message: str
    language: str
    data: dict[str, Any]


@dataclass(frozen=True)
class ResetRequested:
    """Une demande pour un compte connu : le compte (pour l'audit) et le mail à envoyer."""

    user_id: uuid.UUID
    mail: ResetMail


async def request_reset(ctx: Context, email: str) -> ResetRequested | None:
    """Demande de réinitialisation. Toujours la même réponse pour l'appelant. Compte
    local : lien de réinitialisation ; compte OIDC : mail « fournisseur d'identité » ;
    inconnu : rien. Rend le compte concerné (pour l'audit) et le mail à envoyer, jamais à
    l'écran.

    Ticket 32058ae0 : la durée de la réponse ne dit pas si l'adresse a un compte, ni sa
    façon de se connecter. Chaque cas fait le même calcul lent (un argon2, comme la
    connexion, ticket B5), et le mail n'est pas envoyé ici : l'appelant l'envoie après la
    réponse, pour que l'appel au serveur de mail n'entre pas dans sa durée."""
    conn = ctx.conn
    found = await signup_settings.db_get(conn)
    if not (await signup_settings.offered(conn, found, ctx.public_base_url)).reset:
        raise SignupError("disabled", status=403)
    throttled = await _throttled(conn, RESET, email, ctx.ip)
    await asyncio.to_thread(waste_time_like_a_verification)
    if throttled:
        log.warning("reset_rate_limited")
        return None
    existing = await _existing(conn, email)
    if existing is None:
        return None
    base = link_base(ctx.public_base_url)
    lang = _language(existing["language"] or "")
    to = str(existing["email"])
    if existing["password_hash"] is None:
        pending = ResetMail(
            to, "connexion-fournisseur-identite", lang, {"lien_connexion": f"{base}{LOGIN_PATH}"}
        )
    else:
        token = await _new_token(conn, RESET, to, found.link_minutes, user_id=existing["id"])
        pending = ResetMail(
            to,
            "reinitialisation-mot-de-passe",
            lang,
            {
                "nom": existing["display_name"] or existing["email"],
                "lien": f"{base}{RESET_PATH}?jeton={quote(token)}",
                "minutes": found.link_minutes,
            },
        )
    log.info("reset_requested", user_id=str(existing["id"]))
    user_id = existing["id"]
    assert isinstance(user_id, uuid.UUID)
    return ResetRequested(user_id, pending)


async def send_reset_mail(
    pool: asyncpg.Pool, crypto: CryptoService, http: HttpFactory, pending: ResetMail
) -> None:
    """Envoie le mail d'une demande de réinitialisation, après la réponse. Prend sa propre
    connexion : celle de la requête est rendue quand la réponse part. Un échec est
    journalisé, sans rien révéler à l'écran."""
    try:
        async with pool.acquire() as conn:
            await mail.send(
                conn, crypto, http, pending.to, pending.message, pending.language, pending.data
            )
    except MailError as exc:
        log.warning("reset_mail_failed", code=exc.code)


async def check_reset_token(conn: asyncpg.Connection, token: str) -> bool:
    found = await conn.fetchval(
        "SELECT 1 FROM account_tokens WHERE kind = $1 AND token_hash = $2 AND used_at IS NULL "
        "AND expires_at > now()",
        RESET,
        _hash(token),
    )
    return found is not None


async def reset_password(conn: asyncpg.Connection, token: str, password: str) -> uuid.UUID:
    """Remplace le mot de passe, invalide tous les liens en cours du compte et ferme
    toutes ses sessions. Refus nommé : `token_invalid`."""
    row = await conn.fetchrow(
        "SELECT id, user_id FROM account_tokens WHERE kind = $1 AND token_hash = $2 "
        "AND used_at IS NULL AND expires_at > now()",
        RESET,
        _hash(token),
    )
    if row is None or row["user_id"] is None:
        raise SignupError("token_invalid")
    password_hash = await asyncio.to_thread(hash_password, password)
    async with conn.transaction():
        changed = await conn.execute(
            "UPDATE users SET password_hash = $2 WHERE id = $1 AND password_hash IS NOT NULL",
            row["user_id"],
            password_hash,
        )
        if changed != "UPDATE 1":
            raise SignupError("token_invalid")
        # Ticket M2 : un accès volé ne survit pas au changement de mot de passe — connexions
        # OAuth, codes en cours et jetons des compagnons tombent avec les sessions.
        await db_revoke_user_access(conn, row["user_id"])
        await conn.execute(
            "UPDATE account_tokens SET used_at = now() WHERE kind = $1 AND user_id = $2 "
            "AND used_at IS NULL",
            RESET,
            row["user_id"],
        )
    log.info("password_reset", user_id=str(row["user_id"]))
    user_id = row["user_id"]
    assert isinstance(user_id, uuid.UUID)
    return user_id
